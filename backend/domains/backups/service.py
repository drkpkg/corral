"""
Backups of stacks (ADR 0020, steps 2 and 4): take one, read it back, list them. By hand and by
the schedule (domains/backups/clock.py) they are taken the same way.

Taking one is two operations. `backup` holds the stack while its `pre` commands run and its
volumes are frozen into copies; `backup-store` sends the copies, and an apply can go on
meanwhile. Both run on the `long` queue.
"""

from datetime import UTC, datetime

from flask import current_app

from domains.backups import (
    actions,
    copies,
    declared,
    pre,
    room,
    schedule,
    targets,
    upkeep_actions,
    usage,
)
from domains.backups.models import LEVELS, Backup, RecoveryKey, Target, at_least
from domains.backups.port import BackupEngine, BackupTarget
from domains.cluster.connection import incus_for, registered_cluster
from domains.operations import dispatcher, runner
from domains.operations.models import OPEN, Operation
from domains.stacks import names, planner
from domains.stacks import service as stacks
from domains.stacks.models import Stack
from domains.stacks.observe import owned_objects
from infrastructure.database import db
from infrastructure.incus import IncusError, IncusUnreachable, OwnershipError
from infrastructure.restic import Restic
from infrastructure.targets import open_target
from shared.encryption import decrypt
from shared.problem_details import ProblemDetailError

ACTIONS = {**actions.ACTIONS, pre.ACTION.name: pre.ACTION,
           upkeep_actions.FORGET_OLD.name: upkeep_actions.FORGET_OLD}


def _now():
    return datetime.now(UTC)


def _refuse(title: str, detail: str, status: int = 409) -> ProblemDetailError:
    return ProblemDetailError(status, title, detail)


def recovery_key_row() -> RecoveryKey | None:
    return db.session.execute(db.select(RecoveryKey)).scalar_one_or_none()


def place(target: Target, stack: Stack) -> BackupTarget:
    """Where the stack's repository is on the target. The name is for people; the id makes it
    unique."""
    return open_target(target.kind, targets.stored_settings(target),
                       f"{target.prefix}/{stack.name}-{stack.id[:8]}")


def repository(target: Target, stack: Stack, recovery_key: str) -> BackupEngine:
    """One repository per stack and target."""
    return Restic(place(target, stack), recovery_key if target.encrypted else None)


def locked_stack(stack_id: str) -> Stack:
    return db.session.execute(db.select(Stack).filter_by(id=stack_id).with_for_update()
                              .execution_options(populate_existing=True)).scalar_one()


# -- taking one -----------------------------------------------------------------------------------

def marked_volumes(stack: Stack) -> list[str]:
    """The volumes that the applied revision marks `backup: true`."""
    if stack.applied_revision is None:
        return []
    return declared.marked_volumes(stacks.revision_of(stack, stack.applied_revision).normalized)


def _action(name: str, target: str, summary: str, index: int | None = None) -> dict:
    return {"action": name, "target": target, "summary": summary,
            "params": {} if index is None else {"index": index},
            "timeout": ACTIONS[name].timeout}


def _open(kind: str, backup: Backup, steps: list[dict], principal: str,
          deletion_id: str | None = None) -> Operation:
    operation = Operation(stack_id=backup.stack_id, backup_id=backup.id, kind=kind,
                          created_by=principal, deletion_id=deletion_id)
    db.session.add(operation)
    db.session.flush()
    runner.add_steps(operation, steps)
    return operation


def _each(backup: Backup, name: str, verb: str) -> list[dict]:
    return [_action(name, v["name"], f"{verb} volume {v['name']}", index)
            for index, v in enumerate(backup.volumes)]


def _pre_steps(stack: Stack, commands: tuple[dict, ...], owned: list[dict]) -> list[dict]:
    steps = []
    for command in commands:
        service = command["service"]
        found = [o for o in owned if o["kind"] == names.INSTANCE and o["service"] == service]
        if len(found) != 1:
            raise _refuse("Service missing", f"`pre` runs in the instance of {service}, and Incus "
                          f"has {'more than one' if found else 'none'} of this stack.")
        limit = planner.seconds(command["timeout"])
        steps.append({
            "action": pre.ACTION.name, "target": found[0]["name"],
            "summary": f"pre in {service}: {declared.command_text(command)}",
            "params": {"project": found[0]["project"], "name": found[0]["name"],
                       "member": found[0]["member"] or stack.member, "service": service,
                       "exec": command["exec"], "limit": limit},
            "timeout": pre.step_timeout(limit)})
    return steps


def take(stack_name: str, target_name, principal: str) -> dict:
    stack = stacks.get_stack(stack_name, lock=True)
    if target_name is None:
        wanted = declared.applied(stack)
        target_name = wanted.target if wanted else None
    if not isinstance(target_name, str):
        raise _refuse("Missing fields", "target (the name of a backup target)", 422)
    operation = open_backup(stack, targets.find(target_name), principal)
    db.session.commit()
    backup_id = operation.backup_id
    runner.queue(operation)
    return describe(db.session.get(Backup, backup_id))


def _key_refusal() -> ProblemDetailError | None:
    key = recovery_key_row()
    if key is not None and key.downloaded_at is not None:
        return None
    return _refuse("Recovery key not downloaded", "Without it, these backups could not be read "
                   "if corral's database were lost. An admin downloads it from the backups page.")


def _what(stack: Stack, marked: list[str],
          owned: list[dict]) -> tuple[list[dict], ProblemDetailError | None]:
    """(where each marked volume that Incus has is, why not all of them can be backed up)."""
    there = {o["volume"]: o for o in owned if o["kind"] == names.VOLUME and o["volume"]}
    missing = [name for name in marked if name not in there]
    return [{"name": name, "project": there[name]["project"], "pool": there[name]["pool"],
             "member": there[name]["member"] or stack.member, "source": there[name]["name"],
             "size": there[name]["size"]} for name in marked if name in there], \
        _refuse("Volume missing", f"Incus has no volume of this stack for "
                f"{', '.join(missing)}.") if missing else None


def _room_refusal(incus, backup: Backup) -> ProblemDetailError | None:
    short = room.shortage(incus, backup.volumes)
    # What an earlier backup left may be what takes the room. The first step removes it and asks
    # again.
    if short is None or actions.left_something(incus, backup):
        return None
    return _refuse(*short)


def missing_for(stack: Stack, wanted: declared.Declared, owned: list[dict]) -> list[str]:
    """What a backup of this stack needs of it and Incus does not have."""
    refusals = [_what(stack, list(wanted.volumes), owned)[1]]
    try:
        _pre_steps(stack, wanted.pre, owned)
    except ProblemDetailError as error:
        refusals.append(error)
    return [error.detail for error in refusals if error]


def refusals(incus, stack: Stack, wanted: declared.Declared, owned: list[dict]) -> list[str]:
    """Why `open_backup` would refuse now, for a plan. The target is not contacted."""
    volumes, _ = _what(stack, list(wanted.volumes), owned)
    planned = Backup(id="", stack_id=stack.id, revision=stack.applied_revision, volumes=volumes)
    found = [_key_refusal(), _room_refusal(incus, planned)]
    if db.session.execute(db.select(Target.id).filter_by(name=wanted.target)).first() is None:
        found.append(_refuse("No such target", f"There is no backup target {wanted.target}."))
    return missing_for(stack, wanted, owned) + [error.detail for error in found if error]


def open_backup(stack: Stack, target: Target, principal: str,
                scheduled_for: datetime | None = None,
                deletion_id: str | None = None) -> Operation:
    """The caller holds the stack's lock, commits and queues. `deletion_id`: it is the last one,
    and the stack is destroyed after it."""
    refusal = _key_refusal()
    if refusal:
        raise refusal
    marked = marked_volumes(stack)
    if not marked:
        raise _refuse("Nothing to back up", "The applied revision marks no volume with "
                      "`backup: true`.")
    runner.refuse_if_open(stack)
    runner.refuse_if_open(stack, holds_stack=False)
    backup = Backup(stack_id=stack.id, target_id=target.id, revision=stack.applied_revision,
                    created_by=principal, volumes=[], scheduled_for=scheduled_for)
    db.session.add(backup)
    db.session.flush()
    with incus_for(registered_cluster()) as incus:
        try:
            owned = owned_objects(incus, stack.id)
            volumes, refusal = _what(stack, marked, owned)
            if refusal:
                raise refusal
            backup.volumes = [{**volume, "copy": f"corral-backup-{backup.id[:8]}-{index}"}
                              for index, volume in enumerate(volumes)]
            refusal = _room_refusal(incus, backup)
            if refusal:
                raise refusal
        except (IncusError, IncusUnreachable) as error:
            raise _refuse("Incus could not be read", str(error), 503) from None
    wanted = declared.applied(stack)
    return _open("backup", backup, [
        _action("clear-leftovers", stack.name, "remove what an earlier backup left"),
        *(_pre_steps(stack, wanted.pre, owned) if wanted else ()),
        *_each(backup, "snapshot-volume", "snapshot"),
        *_each(backup, "copy-volume", "copy"),
    ], principal, deletion_id)


def check(backup_id: str, principal: str) -> dict:
    """Read all of it back from the target and compare it with what was stored."""
    backup = db.session.get(Backup, backup_id)
    if backup is None:
        raise ProblemDetailError(404, "No such backup", backup_id)
    operation = open_check(locked_stack(backup.stack_id), backup_id, principal)
    db.session.commit()
    runner.queue(operation)
    return describe(db.session.get(Backup, backup_id))


def open_check(stack: Stack, backup_id: str, principal: str,
               deletion_id: str | None = None) -> Operation:
    """The caller holds the stack's lock, commits and queues."""
    # Read again under the lock: it may have been deleted since the caller found it.
    backup = db.session.get(Backup, backup_id, populate_existing=True)
    if backup is None:
        raise ProblemDetailError(404, "No such backup", backup_id)
    if backup.status not in LEVELS:
        raise _refuse("Not a complete backup", f"This backup is {backup.status}.")
    runner.refuse_if_open(stack, holds_stack=False)
    return _open("backup-check", backup, [
        _action("read-description", stack.name, "read the description"),
        *_each(backup, "read-volume", "read back"),
    ], principal, deletion_id)


def newest(stack: Stack) -> Backup | None:
    """The stack's newest backup that is complete, on any target."""
    taken = db.session.execute(db.select(Backup).filter(
        Backup.stack_id == stack.id, Backup.description.is_not(None))
        .order_by(Backup.created_at.desc())).scalars()
    return next((backup for backup in taken if backup.completed), None)


# -- running --------------------------------------------------------------------------------------

def _store_steps(backup: Backup, last: bool) -> list[dict]:
    """`last`: the stack is about to be destroyed, and nothing older is deleted meanwhile."""
    wanted = declared.applied(db.session.get(Stack, backup.stack_id))
    target = db.session.get(Target, backup.target_id)
    return [
        *_each(backup, "store-volume", "send"),
        _action("store-description", "description", "send the description"),
        _action("remove-copies", "copies", "remove the copies"),
        # Retention is about the target the manifest names. Another one is an admin's to clean.
        *([_action("forget-old", target.name, "delete the backups that are too old")]
          if wanted and wanted.target == target.name and not last else ())]


def settle(operation: Operation) -> None:
    """The backup's status follows its operation. The stack's does not: nothing of it changed."""
    backup = db.session.get(Backup, operation.backup_id)
    completed = operation.status == "completed"
    if operation.kind == "backup-check":
        # `unknown` could not read it, which says nothing about the backup. `failed` did.
        if completed:
            backup.status = backup.status if at_least(backup.status, "readable") else "readable"
            backup.readable_at, backup.check_error = _now(), None
        else:
            backup.check_error = operation.error
            if operation.status == "failed":
                backup.status, backup.verified_at = "stored", None
        schedule.finish(operation, completed, operation.error)
        return
    if operation.kind == "backup" and completed:
        # In the same transaction, so a worker that dies here leaves it to be resumed.
        schedule.follow(operation, _open(
            "backup-store", backup, _store_steps(backup, operation.deletion_id is not None),
            operation.created_by, operation.deletion_id))
        return
    # With its description there it is a backup, whatever happened to the copies afterwards.
    backup.status = "stored" if backup.description else operation.status
    backup.error = operation.error
    backup.finished_at = _now()
    schedule.finish(operation, backup.description is not None, operation.error)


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
            db.session.refresh(operation)
            if operation.status not in OPEN:
                # Queued twice. Run again, a failed one would remove a later backup's copies.
                return operation.status
            status = _run(operation)
            runner.queue_following(operation)
            return status
        finally:
            db.session.remove()


def _run(operation: Operation) -> str:
    backup = db.session.get(Backup, operation.backup_id)
    stack = db.session.get(Stack, backup.stack_id)
    target = db.session.get(Target, backup.target_id)
    recovery_key = decrypt(recovery_key_row().key_encrypted)
    values = stacks.secret_values(stack.id)
    hidden = [*stacks.every_secret_value(stack.id), recovery_key, *targets.credentials(target)]
    extras = {
        "backup": backup.id, "recovery_key": recovery_key, "secrets": lambda: values,
        "repository": lambda: repository(target, stack, recovery_key),
        "described": lambda: (stack, stacks.revision_of(stack, backup.revision)),
    }
    with incus_for(registered_cluster()) as incus:
        status = dispatcher.run(operation.id, actions=ACTIONS, incus=incus, extras=extras,
                                settle=settle, secrets=hidden)
        if status == "failed" and operation.kind != "backup-check":
            _clear_after_failure(incus, backup)
    return status


# -- what the API shows ---------------------------------------------------------------------------

def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _sum(backup: Backup, key: str) -> int | None:
    values = [v.get(key) for v in backup.volumes]
    return None if None in values else sum(values)


def not_restorable(backup: Backup) -> str | None:
    """Why this backup cannot be restored, or None when it can."""
    if backup.status not in LEVELS or not backup.description:
        return f"This backup is {backup.status}: only one that was stored whole is restored."
    if not all(v.get("stored") and v.get("sha256") for v in backup.volumes):
        return "The record of this backup lacks what was stored of a volume."
    if not all("idmap" in v for v in backup.volumes):
        # Imported without the map, its files would be shifted to other owners (lab/README.md).
        return ("This backup was taken before corral recorded how each volume's files are "
                "owned, and without that a restored volume would give them to other users. "
                "Take a new backup.")
    return None


def _describe(backup: Backup, stack: Stack, target: Target, operation: Operation | None,
              busy: bool) -> dict:
    doing = operation.kind if operation and operation.status in OPEN else None
    return {
        "id": backup.id, "stack": stack.name, "stack_deleted": stack.status == "deleted",
        "target": target.name, "encrypted": target.encrypted,
        "status": backup.status, "revision": backup.revision,
        "scheduled_for": _iso(backup.scheduled_for), "deletable": not busy,
        "restorable": not_restorable(backup) is None,
        "volumes": [{"name": v["name"], "size": v["size"], "bytes": v.get("bytes"),
                     "sha256": v.get("sha256")} for v in backup.volumes],
        "bytes_read": _sum(backup, "bytes"), "bytes_added": _sum(backup, "added"),
        "error": backup.error, "check_error": backup.check_error,
        "verified_at": _iso(backup.verified_at), "verify_error": backup.verify_error,
        "readable_at": _iso(backup.readable_at), "created_by": backup.created_by,
        "created_at": _iso(backup.created_at), "finished_at": _iso(backup.finished_at),
        "operation": operation.id if operation else None,
        "checking": doing == "backup-check", "verifying": doing == "backup-verify",
    }


def _listed(*where) -> list[dict]:
    last = db.select(Operation.backup_id, db.func.max(Operation.id).label("id")).group_by(
        Operation.backup_id).subquery()
    rows = db.session.execute(
        db.select(Backup, Stack, Target, Operation)
        .join(Stack, Stack.id == Backup.stack_id).join(Target, Target.id == Backup.target_id)
        .outerjoin(last, last.c.backup_id == Backup.id)
        .outerjoin(Operation, Operation.id == last.c.id)
        .filter(*where).order_by(Backup.created_at.desc())).all()
    working = set(db.session.execute(
        db.select(Operation.stack_id).filter(Operation.status.in_(OPEN))).scalars())
    read = usage.readers()
    return [_describe(*row, busy=row[1].id in working or row[0].id in read) for row in rows]


def describe(backup: Backup) -> dict:
    return _listed(Backup.id == backup.id)[0]


def every() -> dict:
    return {"backups": _listed(), "time_zone": schedule.time_zone(),
            "copies_left": schedule.copies_left()}


def of_stack(name: str) -> dict:
    stack = stacks.get_stack(name)
    return {"backups": _listed(Backup.stack_id == stack.id), "volumes": marked_volumes(stack),
            "copy": copies.of_stack(stack.id), **schedule.of_stack(stack)}
