"""
What Incus noticed itself (`/1.0/warnings`): a kernel module missing, a network or pool that did
not start. Shown on the dashboard and on the instance they name. Acknowledging one marks it as
seen; it stays listed until Incus resolves it.
"""

import re
from urllib.parse import urlsplit

from domains.cluster.connection import incus_for, registered_cluster
from infrastructure.incus import IncusError, IncusUnreachable, NotFound
from shared.problem_details import ProblemDetailError

UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
SEVERITY = {"high": 0, "moderate": 1, "low": 2}


def _entity(warning: dict) -> dict | None:
    """`/1.0/instances/edge?project=x` as `{"kind": "instance", "name": "edge", ...}`."""
    url = warning.get("entity_url") or ""
    parts = urlsplit(url).path.split("/")
    if len(parts) != 4 or parts[1] != "1.0":
        return None
    kind = {"instances": "instance", "networks": "network", "storage-pools": "pool"}.get(parts[2])
    return {"kind": kind or parts[2], "name": parts[3], "project": warning.get("project") or None}


def _shape(warning: dict) -> dict:
    return {"uuid": warning.get("uuid"), "type": warning.get("type"),
            "message": warning.get("last_message"), "severity": warning.get("severity"),
            "status": warning.get("status"), "member": warning.get("location") or None,
            "project": warning.get("project") or None, "entity": _entity(warning),
            "count": warning.get("count"), "first_seen_at": warning.get("first_seen_at"),
            "last_seen_at": warning.get("last_seen_at")}


def unresolved(warnings: list[dict]) -> list[dict]:
    """Not yet resolved, worst and newest first."""
    shown = [_shape(w) for w in warnings if w.get("status") != "resolved"]
    shown.sort(key=lambda w: w["last_seen_at"] or "", reverse=True)
    shown.sort(key=lambda w: SEVERITY.get(w["severity"], 3))
    return shown


def listed() -> dict:
    """Every unresolved warning. Unknown when Incus cannot be read."""
    try:
        with incus_for(registered_cluster()) as incus:
            warnings = incus.warnings()
    except (IncusError, IncusUnreachable) as error:
        return {"status": "unknown", "reason": str(error), "warnings": []}
    return {"status": "ok", "warnings": unresolved(warnings)}


def acknowledge(uuid: str) -> None:
    if not UUID.match(uuid):
        raise ProblemDetailError(404, "No such warning", uuid)
    try:
        with incus_for(registered_cluster()) as incus:
            incus.acknowledge_warning(uuid)
    except NotFound:
        raise ProblemDetailError(404, "No such warning", uuid) from None
    except IncusUnreachable as error:
        raise ProblemDetailError(502, "Incus could not be reached", str(error)) from None
    except IncusError as error:
        raise ProblemDetailError(422, "Incus refused", error.message) from None
