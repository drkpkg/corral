"""
The image cache (`/1.0/images`), every project: what each image is, its size, when it was last
used and which instances were made from it. An admin deletes one to free its pool; no instance
depends on it, and the next create downloads it again. An admin also pulls one ahead of a create,
named as a manifest names it (`images:debian/13`, or an OCI reference).
"""

import re
from contextlib import contextmanager

from jsonschema import Draft202012Validator

from domains.cluster.connection import incus_for, registered_cluster
from domains.stacks import manifest
from domains.stacks.planner import image_source
from infrastructure.incus import IncusError, IncusUnreachable, NotFound, Outcome, ScopeError
from shared.problem_details import ProblemDetailError

FINGERPRINT = re.compile(r"^[0-9a-f]{64}$")
WAIT_SECONDS = 60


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
