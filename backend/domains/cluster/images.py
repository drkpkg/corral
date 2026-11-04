"""
The image cache (`/1.0/images`), every project: what each image is, its size, when it was last
used and which instances were made from it. An admin deletes one to free its pool; no instance
depends on it, and the next create downloads it again. An admin also pulls one ahead of a create,
named as a manifest names it (`images:debian/13`, or an OCI reference).

The remote catalog is what images.linuxcontainers.org offers, read from the server itself and kept
for an hour: each product's latest build, whether it has a container and a VM image, and which
cached images came from it.
"""

import re
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import lru_cache

from flask import current_app
from jsonschema import Draft202012Validator

from domains.cluster.connection import incus_for, registered_cluster
from domains.stacks import manifest
from domains.stacks.planner import INCUS_IMAGES, image_source
from infrastructure import simplestreams
from infrastructure.incus import IncusError, IncusUnreachable, NotFound, Outcome, ScopeError
from shared.problem_details import ProblemDetailError

FINGERPRINT = re.compile(r"^[0-9a-f]{64}$")
WAIT_SECONDS = 60
CATALOG_SECONDS = 3600
REFRESH_SECONDS = 60   # a refresh asked sooner is answered from what was read
TRANSPORT = "corral_simplestreams_transport"   # tests set an httpx transport here
# Incus names an architecture as the kernel does; simplestreams as Debian does.
ARCHITECTURES = {"x86_64": "amd64", "aarch64": "arm64", "armv7l": "armhf", "i686": "i386",
                 "ppc64le": "ppc64el", "s390x": "s390x", "riscv64": "riscv64",
                 "loongarch64": "loong64"}

_catalog: dict = {"read_at": 0.0, "fetched_at": None, "images": None}
_catalog_lock = threading.Lock()


def listed() -> dict:
    try:
        with incus_for(registered_cluster()) as incus:
            scope = incus.all_projects()
            images = incus.images(scope)
            instances = incus.list_instances(scope)
    except (IncusError, IncusUnreachable) as error:
        return {"status": "unknown", "reason": str(error), "images": []}
    made_from: dict[tuple, list[str]] = {}
    for instance in instances:
        base = (instance.get("config") or {}).get("volatile.base_image")
        made_from.setdefault((instance.get("project"), base), []).append(instance["name"])
    shown = []
    for image in images:
        properties = image.get("properties") or {}
        source = image.get("update_source") or {}
        aliases = [a.get("name") for a in image.get("aliases") or []]
        shown.append({
            "fingerprint": image.get("fingerprint"), "project": image.get("project"),
            "description": properties.get("description") or ", ".join(aliases) or None,
            "type": image.get("type"), "size": image.get("size"),
            "source": f"{source.get('server', '')} {source.get('alias', '')}".strip() or None,
            "cached": image.get("cached", False), "auto_update": image.get("auto_update", False),
            "aliases": aliases, "created_at": image.get("created_at"),
            "last_used_at": image.get("last_used_at"),
            "made_from": sorted(made_from.get((image.get("project"), image.get("fingerprint")),
                                              [])),
        })
    shown.sort(key=lambda i: i["last_used_at"] or "", reverse=True)
    return {"status": "ok", "images": shown}


def remote(refresh: bool = False) -> dict:
    try:
        fetched_at, catalog = _remote_catalog(refresh)
    except simplestreams.CatalogUnreadable as error:
        return {"status": "unknown", "reason": str(error), "server": INCUS_IMAGES, "images": []}
    architectures, cached = _cluster_side()
    shown = []
    for entry in catalog:
        local = None if cached is None else [
            {key: image[key] for key in ("project", "fingerprint", "type")} for image in cached
            if image["alias"] in entry["aliases"]
            and image["architecture"] == entry["architecture"]]
        shown.append({**entry, "local": local})
    return {"status": "ok", "server": INCUS_IMAGES, "fetched_at": fetched_at,
            "architectures": architectures, "images": shown}


def _remote_catalog(refresh: bool) -> tuple[str, list[dict]]:
    with _catalog_lock:
        age = time.monotonic() - _catalog["read_at"]
        if (_catalog["images"] is None or age >= CATALOG_SECONDS
                or (refresh and age >= REFRESH_SECONDS)):
            products = simplestreams.products(INCUS_IMAGES, current_app.extensions.get(TRANSPORT))
            entries = [e for e in (_catalog_entry(p) for p in products.values()) if e]
            entries.sort(key=lambda e: (e["os"].lower(), _descending(e["alias"]),
                                        e["variant"] != "default", e["variant"],
                                        e["architecture"] or ""))
            _catalog.update(read_at=time.monotonic(), images=entries,
                            fetched_at=datetime.now(UTC).isoformat())
        return _catalog["fetched_at"], _catalog["images"]


def forget_catalog() -> None:
    with _catalog_lock:
        _catalog.update(read_at=0.0, fetched_at=None, images=None)


def _catalog_entry(product: dict) -> dict | None:
    """A product's latest build. A container image needs `incus.tar.xz` and a root file system,
    a VM image `incus.tar.xz` and a disk; a product with neither, or with no alias a manifest
    accepts, is left out."""
    versions = product.get("versions") or {}
    accepted = _incus_reference()
    aliases = [a for a in (product.get("aliases") or "").split(",")
               if accepted.match(f"images:{a}")]
    if not versions or not aliases:
        return None
    serial = max(versions)
    items = {item.get("ftype"): item for item in (versions[serial].get("items") or {}).values()}
    if "incus.tar.xz" not in items:
        return None
    root = items.get("squashfs") or items.get("root.tar.xz")
    disk = items.get("disk-kvm.img")
    if not root and not disk:
        return None
    return {
        "alias": min(aliases, key=lambda a: (len(a), not re.search(r"\d", a), a)),
        "aliases": aliases, "os": product.get("os") or aliases[0].split("/")[0],
        "release": product.get("release"), "release_title": product.get("release_title"),
        "variant": product.get("variant") or "default", "architecture": product.get("arch"),
        "serial": serial, "built_at": _built_at(serial),
        "container_size": root.get("size") if root else None,
        "vm_size": disk.get("size") if disk else None,
        "requirements": product.get("requirements") or {},
    }


def _built_at(serial: str) -> str | None:
    try:
        built = datetime.strptime(serial, "%Y%m%d_%H:%M").replace(tzinfo=UTC)
    except ValueError:
        return None
    return built.isoformat()


def _descending(alias: str) -> tuple:
    """`ubuntu/26.04` before `ubuntu/24.04`, `alpine/edge` after the numbered releases."""
    parts = re.split(r"(\d+)", alias)
    return tuple((0, -int(p)) if p.isdigit() else (1, p) for p in parts if p)


def _cluster_side() -> tuple[list[str] | None, list[dict] | None]:
    """The members' architectures, as the catalog names them, and the cached images that came
    from the catalog's server. None for what Incus did not answer: unknown, never empty."""
    try:
        with incus_for(registered_cluster()) as incus:
            members = incus.members()
            images = incus.images(incus.all_projects())
    except (IncusError, IncusUnreachable):
        return None, None
    architectures = sorted({ARCHITECTURES.get(m.get("architecture"), m.get("architecture"))
                            for m in members if m.get("architecture")})
    server = INCUS_IMAGES.rstrip("/")
    cached = [{"project": image.get("project"), "fingerprint": image.get("fingerprint"),
               "type": image.get("type"), "alias": (image.get("update_source") or {}).get("alias"),
               "architecture": ARCHITECTURES.get(image.get("architecture"),
                                                 image.get("architecture"))}
              for image in images
              if ((image.get("update_source") or {}).get("server") or "").rstrip("/") == server]
    return architectures or None, cached


@lru_cache(maxsize=1)
def _incus_reference() -> re.Pattern:
    """The manifest's pattern for `image.incus`, so the catalog offers only what a plan accepts."""
    branches = manifest.schema()["$defs"]["service"]["properties"]["image"]["oneOf"]
    incus = next(b["properties"]["incus"] for b in branches if "incus" in b["properties"])
    return re.compile(incus["pattern"])


def _image_problems(image) -> list[str]:
    schema = manifest.schema()
    validator = Draft202012Validator(
        {"$defs": schema["$defs"], "$ref": "#/$defs/service/properties/image"})
    return [error.message for error in validator.iter_errors(image)]


@contextmanager
def _incus(project: str):
    try:
        with incus_for(registered_cluster()) as incus:
            yield incus, incus.scope(project)
    except ScopeError as error:
        raise ProblemDetailError(404, "No such project", str(error)) from None
    except NotFound as error:
        raise ProblemDetailError(404, "No such image", error.message) from None
    except IncusUnreachable as error:
        raise ProblemDetailError(502, "Incus could not be reached", str(error)) from None
    except IncusError as error:
        raise ProblemDetailError(422, "Incus refused", error.message) from None


def _answer(result, done: str, pending: str) -> dict:
    if result.outcome is Outcome.SUCCESS:
        return {"outcome": "succeeded", "message": done}
    if result.outcome in (Outcome.FAILURE, Outcome.CANCELLED):
        return {"outcome": "failed", "message": result.error or result.outcome.value}
    return {"outcome": "unknown", "message": pending}


def pull(body: dict) -> dict:
    image, kind = body["image"], body.get("type", "container")
    problems = _image_problems(image)
    if kind not in ("container", "vm"):
        problems.append("type: container or vm")
    if problems:
        raise ProblemDetailError(422, "Invalid image", "; ".join(problems))
    label = image.get("oci") or image.get("incus")
    with _incus(body["project"]) as (incus, scope):
        operation = incus.pull_image(scope, image_source(image),
                                     "virtual-machine" if kind == "vm" else "container")
        result = incus.wait(operation, WAIT_SECONDS)
    return _answer(result, f"{label} downloaded",
                   f"{label} is still downloading; it is listed once it finishes")


def delete(project: str, fingerprint: str) -> dict:
    if not FINGERPRINT.match(fingerprint):
        raise ProblemDetailError(404, "No such image", fingerprint)
    with _incus(project) as (incus, scope):
        result = incus.wait(incus.delete_image(scope, fingerprint), WAIT_SECONDS)
    return _answer(result, f"image {fingerprint[:12]} deleted",
                   "the delete did not finish in time; list again")
