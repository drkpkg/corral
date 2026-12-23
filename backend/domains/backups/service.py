"""
Backups of stacks (ADR 0020, step 2): take one by hand, read it back, list them.

Taking one is two operations. `backup` holds the stack while its volumes are frozen into copies;
`backup-store` sends the copies, and an apply can go on meanwhile. Both run on the `long` queue.
"""

from datetime import UTC, datetime

from flask import current_app

from domains.backups import actions, targets
from domains.backups.models import Backup, RecoveryKey, Target
from domains.backups.port import BackupEngine
from domains.cluster.connection import incus_for, registered_cluster
from domains.cluster.sizes import parse_size
from domains.operations import dispatcher, runner
from domains.operations.models import OPEN, Operation
from domains.stacks import names
from domains.stacks import service as stacks
from domains.stacks.models import Stack
from domains.stacks.observe import owned_objects
from infrastructure.database import db
from infrastructure.incus import IncusError, IncusUnreachable, OwnershipError
from infrastructure.restic import Restic
from infrastructure.targets import open_target
from shared.encryption import decrypt
from shared.problem_details import ProblemDetailError

# Their copies share blocks with the volume. Any other driver writes every byte again.
_SHARING_DRIVERS = ("btrfs", "zfs", "ceph")
_ROOM = 1 << 30             # what a sharing copy may need while the volume goes on changing


def _now():
    return datetime.now(UTC)


def _refuse(title: str, detail: str, status: int = 409) -> ProblemDetailError:
    return ProblemDetailError(status, title, detail)


def recovery_key_row() -> RecoveryKey | None:
    return db.session.execute(db.select(RecoveryKey)).scalar_one_or_none()


def repository(target: Target, stack: Stack, recovery_key: str) -> BackupEngine:
    """One repository per stack and target. The name is for people; the id makes it unique."""
    prefix = f"{target.prefix}/{stack.name}-{stack.id[:8]}"
    return Restic(open_target(target.kind, targets.stored_settings(target), prefix),
                  recovery_key if target.encrypted else None)


# -- taking one -----------------------------------------------------------------------------------

def marked_volumes(stack: Stack) -> list[str]:
    """The volumes that the applied revision marks `backup: true`."""
    if stack.applied_revision is None:
        return []
    spec = stacks.revision_of(stack, stack.applied_revision).normalized["spec"]
    return [name for name, volume in (spec.get("volumes") or {}).items() if volume.get("backup")]


def _require_room(incus, volumes: list[dict]) -> None:
    pools: dict[tuple, int] = {}
    for volume in volumes:
        key = (volume["pool"], volume["member"])
        pools[key] = pools.get(key, 0) + parse_size(volume["size"])
    for (pool, member), size in pools.items():
        scope = incus.member_scope(member)
        space = (incus.pool_resources(scope, pool) or {}).get("space") or {}
        if not space.get("total") or space.get("used") is None:
            raise _refuse("Free space unknown", f"The free space of pool {pool} on {member} could "
                          f"not be read, and the copies need room.")
        free = space["total"] - space["used"]
        shares = incus.pool(scope, pool).data["driver"] in _SHARING_DRIVERS
        needed = _ROOM if shares else 2 * size         # the snapshot and the copy
        if free < needed:
            raise _refuse("Not enough space", f"Pool {pool} on {member} has {free >> 20} MiB free, "
                          f"and copying the volumes may need {needed >> 20} MiB.")


def _action(name: str, target: str, summary: str, index: int | None = None) -> dict:
    return {"action": name, "target": target, "summary": summary,
            "params": {} if index is None else {"index": index},
            "timeout": actions.ACTIONS[name].timeout}


def _open(kind: str, backup: Backup, steps: list[dict], principal: str) -> Operation:
    operation = Operation(stack_id=backup.stack_id, backup_id=backup.id, kind=kind,
                          created_by=principal)
    db.session.add(operation)
    db.session.flush()
    runner.add_steps(operation, steps)
    return operation


def _each(backup: Backup, name: str, verb: str) -> list[dict]:
    return [_action(name, v["name"], f"{verb} volume {v['name']}", index)
            for index, v in enumerate(backup.volumes)]


def take(stack_name: str, target_name, principal: str) -> dict:
    stack = stacks.get_stack(stack_name, lock=True)
    if not isinstance(target_name, str):
        raise _refuse("Missing fields", "target (the name of a backup target)", 422)
    target = targets.find(target_name)
    key = recovery_key_row()
    if key is None or key.downloaded_at is None:
        raise _refuse("Recovery key not downloaded", "Without it, these backups could not be read "
                      "if corral's database were lost. An admin downloads it from the backups "
                      "page.")
    marked = marked_volumes(stack)
    if not marked:
        raise _refuse("Nothing to back up", "The applied revision marks no volume with "
                      "`backup: true`.")
    runner.refuse_if_open(stack)
    runner.refuse_if_open(stack, holds_stack=False)
    backup = Backup(stack_id=stack.id, target_id=target.id, revision=stack.applied_revision,
                    created_by=principal, volumes=[])
    db.session.add(backup)
    db.session.flush()
    with incus_for(registered_cluster()) as incus:
        try:
            owned = {o["volume"]: o for o in owned_objects(incus, stack.id)
                     if o["kind"] == names.VOLUME and o["volume"]}
            missing = [name for name in marked if name not in owned]
            if missing:
                raise _refuse("Volume missing", f"Incus has no volume of this stack for "
                              f"{', '.join(missing)}.")
            backup.volumes = [{
                "name": name, "project": owned[name]["project"], "pool": owned[name]["pool"],
                "member": owned[name]["member"] or stack.member, "source": owned[name]["name"],
                "size": owned[name]["size"], "copy": f"corral-backup-{backup.id[:8]}-{index}",
            } for index, name in enumerate(marked)]
            _require_room(incus, backup.volumes)
        except (IncusError, IncusUnreachable) as error:
            raise _refuse("Incus could not be read", str(error), 503) from None
    operation = _open("backup", backup, [
        _action("clear-leftovers", stack.name, "remove what an earlier backup left"),
        *_each(backup, "snapshot-volume", "snapshot"),
        *_each(backup, "copy-volume", "copy"),
    ], principal)
    db.session.commit()
    backup_id = backup.id
    runner.queue(operation)
    return describe(db.session.get(Backup, backup_id))


def check(backup_id: str, principal: str) -> dict:
    """Read all of it back from the target and compare it with what was stored."""
    backup = db.session.get(Backup, backup_id)
    if backup is None:
        raise ProblemDetailError(404, "No such backup", backup_id)
    stack = db.session.execute(db.select(Stack).filter_by(id=backup.stack_id)
                               .with_for_update()).scalar_one()
    if backup.status not in ("stored", "readable"):
        raise _refuse("Not a complete backup", f"This backup is {backup.status}.")
    runner.refuse_if_open(stack, holds_stack=False)
    operation = _open("backup-check", backup, [
        _action("read-description", stack.name, "read the description"),
        *_each(backup, "read-volume", "read back"),
    ], principal)
    db.session.commit()
    runner.queue(operation)
    return describe(db.session.get(Backup, backup_id))


# -- running --------------------------------------------------------------------------------------

def settle(operation: Operation) -> None:
    """The backup's status follows its operation. The stack's does not: nothing of it changed."""
    backup = db.session.get(Backup, operation.backup_id)
    completed = operation.status == "completed"
    if operation.kind == "backup-check":
        # What could not be read says nothing about the backup; what differs does.
        if completed:
            backup.status, backup.readable_at, backup.check_error = "readable", _now(), None
        else:
            backup.check_error = operation.error
            if operation.status == "failed":
                backup.status = "stored"
        return
    if operation.kind == "backup" and completed:
        # In the same transaction, so a worker that dies here leaves it to be resumed.
        _open("backup-store", backup, [
            *_each(backup, "store-volume", "send"),
            _action("store-description", "description", "send the description"),
            _action("remove-copies", "copies", "remove the copies"),
        ], operation.created_by)
        return
    # With its description there it is a backup, whatever happened to the copies afterwards.
    backup.status = "stored" if backup.description else operation.status
    backup.error = operation.error
    backup.finished_at = _now()


def _clear_after_failure(incus, backup: Backup) -> None:
    """A step that failed is over, so its copies serve nobody. If they cannot be removed now, the
    next backup of the stack does it. After an `unknown` one nothing is touched."""
    try:
        actions.clear(incus, backup, lambda operation: incus.wait(operation, 60))
    except (IncusError, IncusUnreachable, OwnershipError) as error:
        current_app.logger.warning("copies of backup %s were left: %s", backup.id, error)


def run_operation(operation_id: int) -> str:
    """The job (domains/operations/runner.py)."""
    operation = db.session.get(Operation, operation_id)
    if operation is None:
        return "missing"
    with runner.held(operation_id) as ours:
        if not ours:
            return "locked"
        try:
            status = _run(operation)
            following = db.session.execute(db.select(Operation).filter(
                Operation.backup_id == operation.backup_id, Operation.id > operation_id,
                Operation.status.in_(OPEN))).scalar_one_or_none()
            if following is not None:
                runner.queue(following)
            return status
        finally:
            db.session.remove()


def _run(operation: Operation) -> str:
    backup = db.session.get(Backup, operation.backup_id)
    stack = db.session.get(Stack, backup.stack_id)
    target = db.session.get(Target, backup.target_id)
    recovery_key = decrypt(recovery_key_row().key_encrypted)
    values = stacks.secret_values(stack.id)
    credentials = [str(targets.stored_settings(target).get(name) or "")
                   for name in targets.secret_fields(target.kind)]
    extras = {
        "backup": backup.id, "recovery_key": recovery_key, "secrets": lambda: values,
        "repository": lambda: repository(target, stack, recovery_key),
        "described": lambda: (stack, stacks.revision_of(stack, backup.revision)),
    }
    with incus_for(registered_cluster()) as incus:
        status = dispatcher.run(operation.id, actions=actions.ACTIONS, incus=incus, extras=extras,
                                settle=settle,
                                secrets=[*values.values(), *credentials, recovery_key])
        if status == "failed" and operation.kind != "backup-check":
            _clear_after_failure(incus, backup)
    return status


# -- what the API shows ---------------------------------------------------------------------------

def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _sum(backup: Backup, key: str) -> int | None:
    values = [v.get(key) for v in backup.volumes]
    return None if None in values else sum(values)


RESTORABLE = ("stored", "readable")


def not_restorable(backup: Backup) -> str | None:
    """Why this backup cannot be restored, or None when it can."""
    if backup.status not in RESTORABLE or not backup.description:
        return f"This backup is {backup.status}: only one that was stored whole is restored."
    if not all(v.get("stored") and v.get("sha256") for v in backup.volumes):
        return "The record of this backup lacks what was stored of a volume."
    if not all("idmap" in v for v in backup.volumes):
        # Imported without the map, its files would be shifted to other owners (lab/README.md).
        return ("This backup was taken before corral recorded how each volume's files are "
                "owned, and without that a restored volume would give them to other users. "
                "Take a new backup.")
    return None


def _describe(backup: Backup, stack: str, target: Target, operation: Operation | None) -> dict:
    return {
        "id": backup.id, "stack": stack, "target": target.name, "encrypted": target.encrypted,
        "status": backup.status, "revision": backup.revision,
        "restorable": not_restorable(backup) is None,
        "volumes": [{"name": v["name"], "size": v["size"], "bytes": v.get("bytes"),
                     "sha256": v.get("sha256")} for v in backup.volumes],
        "bytes_read": _sum(backup, "bytes"), "bytes_added": _sum(backup, "added"),
        "error": backup.error, "check_error": backup.check_error,
        "readable_at": _iso(backup.readable_at), "created_by": backup.created_by,
        "created_at": _iso(backup.created_at), "finished_at": _iso(backup.finished_at),
        "operation": operation.id if operation else None,
        "checking": bool(operation and operation.kind == "backup-check"
                         and operation.status in OPEN),
    }


def _listed(*where) -> list[dict]:
    last = db.select(Operation.backup_id, db.func.max(Operation.id).label("id")).group_by(
        Operation.backup_id).subquery()
    rows = db.session.execute(
        db.select(Backup, Stack.name, Target, Operation)
        .join(Stack, Stack.id == Backup.stack_id).join(Target, Target.id == Backup.target_id)
        .outerjoin(last, last.c.backup_id == Backup.id)
        .outerjoin(Operation, Operation.id == last.c.id)
        .filter(*where).order_by(Backup.created_at.desc()))
    return [_describe(*row) for row in rows]


def describe(backup: Backup) -> dict:
    return _listed(Backup.id == backup.id)[0]


def every() -> list[dict]:
    return _listed()


def of_stack(name: str) -> dict:
    stack = stacks.get_stack(name)
    return {"backups": _listed(Backup.stack_id == stack.id), "volumes": marked_volumes(stack)}
