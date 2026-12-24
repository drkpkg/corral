"""
What the panel reads about restores (ADR 0020, "As built: step 3"): what a backup can be
restored into, and what the restores of a stack kept or left in Incus.
"""

from domains.backups import restore_plan
from domains.backups import service as backups
from domains.backups.models import Backup, Restore
from domains.backups.restore import UNFINISHED, continuable, latest, unplaced
from domains.cluster.connection import incus_for, registered_cluster
from domains.operations import runner
from domains.operations.models import Operation
from domains.stacks import service as stacks
from domains.stacks.models import Stack
from infrastructure.database import db
from infrastructure.incus import IncusError, IncusUnreachable, ScopeError
from infrastructure.incus.ownership import ROLE_KEY
from shared.problem_details import ProblemDetailError


def _unfinished(stack_id: str) -> str | None:
    """The stack's latest restore, when it left a volume imported and not in place: Incus still
    holds it, and a plan for another restore is refused until it is continued or discarded."""
    restore = latest(stack_id)
    if restore is not None and restore.status in UNFINISHED and any(
            v.get("imported") and not v.get("placed") for v in restore.volumes):
        return restore.id
    return None


def options(backup_id: str) -> dict:
    """What the restore form needs, from the database alone."""
    backup = db.session.get(Backup, backup_id)
    if backup is None:
        raise ProblemDetailError(404, "No such backup", f"No backup {backup_id}.")
    refusal = backups.not_restorable(backup)
    if refusal is None and backups.recovery_key_row() is None:
        refusal = "This corral has no recovery key."
    default_pool = registered_cluster().stack_pool or ""
    targets = []
    for stack in db.session.execute(db.select(Stack).filter(
            Stack.status != "deleted", Stack.latest_revision > 0, Stack.role.is_(None))
            .order_by(Stack.name)).scalars():
        revision = stacks.revision_of(stack, stack.applied_revision or stack.latest_revision)
        holder = runner.open_operation(stack.id)
        targets.append({
            "stack": stack.name, "same": stack.id == backup.stack_id, "status": stack.status,
            "revision": revision.number, "applied": stack.applied_revision is not None,
            "open_operation": holder.id if holder else None,
            "unfinished_restore": _unfinished(stack.id),
            "volumes": [{"name": name, "size": volume["size"],
                         "pool": volume.get("pool") or default_pool}
                        for name, volume in (revision.normalized["spec"].get("volumes")
                                             or {}).items()],
        })
    targets.sort(key=lambda t: (not t["same"], t["stack"]))
    return {"backup": backups.describe(backup), "refusal": refusal, "targets": targets}


def _used(incus, scopes: dict, volume: dict) -> int | None:
    """What the volume holds, or None when Incus cannot say (unknown is not zero)."""
    project, member = volume.get("project") or "default", volume.get("location") or None
    try:
        if (project, member) not in scopes:
            scopes[(project, member)] = incus.scope(project, target=member)
        usage = incus.volume_state(scopes[(project, member)], volume["pool"], "custom",
                                   volume["name"]).get("usage") or {}
    except (IncusError, IncusUnreachable, ScopeError):
        return None
    return usage.get("used")


def _volume(incus, scopes: dict, volume: dict) -> dict:
    return {"name": volume["name"], "pool": volume["pool"],
            "member": volume.get("location") or None,
            "size": (volume.get("config") or {}).get("size") or None,
            "used": _used(incus, scopes, volume)}


def of_stack(name: str) -> dict:
    """The stack's restores, newest first, each with the volumes it kept or left in Incus, and
    the volumes that carry a restore's keys without a record here."""
    stack = stacks.get_stack(name)
    rows = db.session.execute(db.select(Restore).filter_by(stack_id=stack.id)
                              .order_by(Restore.created_at.desc())).scalars().all()
    held, cut, described, reason = {}, {}, {}, None
    try:
        with incus_for(registered_cluster()) as incus:
            seen = restore_plan.look(incus, stack.id)
            held = seen.of_restores()
            cut = {restore: restore_plan.clear_problems(seen, stack.name, restore,
                                                        unplaced(stack.id, restore))
                   for restore in held}
            scopes: dict = {}
            described = {volume["name"]: _volume(incus, scopes, volume)
                         for found in held.values() for volume, _ in found}
    except (IncusError, IncusUnreachable) as error:
        held, cut, described, reason = {}, {}, {}, str(error)
    busy = runner.open_operation(stack.id) is not None

    def part(restore: str, role: str, kind: str) -> dict | None:
        for volume, found in held.get(restore, []):
            if found == kind and (volume.get("config") or {}).get(ROLE_KEY) == role:
                return described[volume["name"]]
        return None

    restores, newest = [], latest(stack.id)
    for row in rows:
        backup = db.session.get(Backup, row.backup_id) if row.backup_id else None
        source = db.session.get(Stack, backup.stack_id) if backup else None
        restores.append({
            "id": row.id,
            "backup": {"id": backup.id, "stack": source.name,
                       "created_at": backup.created_at.isoformat()} if backup else None,
            "status": row.status, "error": row.error, "created_by": row.created_by,
            "created_at": row.created_at.isoformat(),
            "finished_at": row.finished_at.isoformat() if row.finished_at else None,
            "operation": db.session.execute(db.select(db.func.max(Operation.id)).filter(
                Operation.restore_id == row.id)).scalar(),
            "continuable": continuable(row, newest),
            "discardable": bool(held.get(row.id)) and not busy and not cut.get(row.id),
            "volumes": [{"role": v["to"], "from": v["from"],
                         "kept": part(row.id, v["to"], restore_plan.KEPT),
                         "incoming": part(row.id, v["to"], restore_plan.LEFT)}
                        for v in row.volumes],
        })
    known = {row.id for row in rows}
    unrecorded = [{**described[volume["name"]], "restore": restore,
                   "role": (volume.get("config") or {}).get(ROLE_KEY) or "", "kind": kind}
                  for restore, found in sorted(held.items()) if restore not in known
                  for volume, kind in found]
    return {"incus": "ok" if reason is None else "unknown", "reason": reason,
            "restores": restores, "unrecorded": unrecorded}
