"""
What of a stack's manifest the temporary copy keeps that a backup is verified in (ADR 0020,
"Verification" and "As built: step 5"). Nothing here reads Incus or the database.

It is an allowlist. The copy runs next to the stack it was made from, with the same data and the
same secrets, so a key corral does not know the effect of refuses the copy. It is never left out
without a word, and never kept.
"""

import copy as copies
import re
from dataclasses import dataclass

from domains.stacks import addresses

_KEPT_CONFIG = re.compile(
    r"limits\..+|security\.(nesting|secureboot|csm|syscalls\..+|guestapi.*|idmap\..+)"
    r"|linux\.sysctl\..+|cloud-init\..+|user\..+|oci\..+")
_DROPPED_CONFIG = re.compile(
    r"(boot|snapshots|migration|cluster|placement|security\.protection)\..+")
_KEPT_SERVICE = ("type", "image", "resources", "env", "mounts", "files")
_KNOWN_SERVICE = (*_KEPT_SERVICE, "update", "probes", "routes", "gpu", "egress", "incus")


@dataclass(frozen=True)
class Copy:
    """`problems` says why there can be no copy. `dropped` says what the copy will not have, for
    whoever reads the plan."""
    manifest: dict
    dropped: tuple[str, ...]
    problems: tuple[str, ...]


def _devices(name: str, devices: dict) -> tuple[list[str], list[str]]:
    """(what is left out, why there can be no copy)."""
    dropped, problems = [], []
    for device, options in sorted(devices.items()):
        if options.get("type") != "proxy":
            problems.append(f"{name} has device {device} ({options.get('type')}), and a copy gets "
                            f"none but its disk, its volumes and an isolated network")
        elif options.get("bind") not in (None, "", "host"):
            problems.append(f"{name} has proxy {device} with bind={options['bind']}, which "
                            f"reaches the member's network from inside")
        else:
            dropped.append(f"{name}: proxy {device}, which listens on the member")
    return dropped, problems


def _config(name: str, config: dict) -> tuple[dict, list[str], list[str]]:
    """(what is kept, what is left out, why there can be no copy)."""
    kept, dropped, problems = {}, [], []
    for key, value in sorted(config.items()):
        if _KEPT_CONFIG.fullmatch(key):
            kept[key] = value
        elif _DROPPED_CONFIG.fullmatch(key):
            dropped.append(f"{name}: {key}")
        else:
            problems.append(f"{name} sets {key}, and what it would let a copy reach is not known")
    if any(key.startswith("cloud-init.") for key in kept):
        dropped.append(f"{name}: cloud-init runs again, with no network to install from")
    return kept, dropped, problems


def _service(name: str, service: dict) -> tuple[dict, list[str], list[str]]:
    kept = {key: copies.deepcopy(service[key]) for key in _KEPT_SERVICE if key in service}
    probes = service.get("probes") or {}
    if probes.get("ready"):
        kept["probes"] = {"ready": copies.deepcopy(probes["ready"])}
    incus = service.get("incus") or {}
    dropped, problems = _devices(name, incus.get("devices") or {})
    config, more_dropped, more_problems = _config(name, incus.get("config") or {})
    dropped, problems = dropped + more_dropped, problems + more_problems
    if config:
        kept["incus"] = {"config": config}
    if service.get("routes"):
        dropped.append(f"{name}: its routes")
    if probes.get("live"):
        dropped.append(f"{name}: its live probe")
    if service.get("gpu"):
        problems.append(f"{name} has a GPU, and the stack may be using it")
    if service.get("egress"):
        dropped.append(f"{name}: its egress rules")
    problems += [f"{name} declares {key}, which a copy does not know"
                 for key in sorted(set(service) - set(_KNOWN_SERVICE))]
    return kept, dropped, problems


def _untested(spec: dict) -> list[str]:
    """The backed-up volumes that no probe says anything about."""
    tested = {mount["volume"] for service in spec["services"].values()
              if (service.get("probes") or {}).get("ready")
              for mount in service.get("mounts") or []}
    return [name for name, volume in (spec.get("volumes") or {}).items()
            if volume.get("backup") and name not in tested]


def of(normalized: dict, name: str) -> Copy:
    """The manifest of the copy called `name`, and what is said of it."""
    spec = normalized["spec"]
    services, dropped, problems = {}, [], []
    for service_name, service in spec["services"].items():
        services[service_name], less, why = _service(service_name, service)
        dropped, problems = dropped + less, problems + why
    volumes = copies.deepcopy(spec.get("volumes") or {})
    dropped += [f"volume {volume}: made empty, because it is not backed up"
                for volume, declared in volumes.items() if not declared.get("backup")]
    problems += [f"volume {volume} is mounted by no service with a ready probe, so nothing would "
                 f"tell whether it works" for volume in _untested(spec)]
    made = {"metadata": {"name": name, "project": normalized["metadata"]["project"]},
            "spec": {"placement": {}, "volumes": volumes, "services": services,
                     "secrets": copies.deepcopy(spec.get("secrets") or {})}}
    problems += [f"${{services.{pinned}.ipv4}} is used outside a proxy that listens on the "
                 f"member, and a copy has no fixed address"
                 for pinned in sorted(addresses.pinned_services(made))]
    dropped.append("the copy reaches nothing but itself: the names of other stacks and of the "
                   "internet do not resolve in it")
    return Copy(made, tuple(dropped), tuple(problems))


def restored(manifest: dict) -> list[str]:
    """The volumes of a copy that come from the backup. The others are made empty."""
    return [name for name, volume in manifest["spec"]["volumes"].items() if volume.get("backup")]


def values(rendered: dict, original: str) -> dict:
    """What `${...}` stands for in a copy: its own hosts, and the original's name, which its data
    and its configuration may hold."""
    return {**rendered, "stack.name": original}
