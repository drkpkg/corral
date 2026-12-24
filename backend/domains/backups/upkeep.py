"""
Keeping a stack's repositories in order (ADR 0020, "Schedule and retention"): the weekly prune,
and the deletion of one backup, which an admin asks for.

Both run on the `long` queue and hold nothing of the stack, so an apply can go on meanwhile.
Neither starts beside another operation on the stack's backups.
"""

from domains.backups import declared, schedule, targets, upkeep_actions, usage
from domains.backups import service as backups
from domains.backups.models import Backup, Target
from domains.operations import dispatcher, runner
from domains.operations.models import Operation
from domains.stacks import service as stacks
from domains.stacks.models import Stack
from infrastructure.database import db
from shared.encryption import decrypt
from shared.problem_details import ProblemDetailError

# An upload that is running is far younger, and a day covers a server whose clock changes.
_CUT_UPLOAD = 24 * 3600


def _action(name: str, target: str, summary: str, /, **params) -> dict:
    return {"action": name, "target": target, "summary": summary, "params": params,
            "timeout": upkeep_actions.ACTIONS[name].timeout}


def _open(kind: str, stack: Stack, steps: list[dict], principal: str,
          backup: Backup | None = None) -> Operation:
    operation = Operation(stack_id=stack.id, backup_id=backup.id if backup else None, kind=kind,
                          created_by=principal)
    db.session.add(operation)
    db.session.flush()
    runner.add_steps(operation, steps)
    return operation


def _refuse_if_open(stack: Stack) -> None:
    runner.refuse_if_open(stack)
    runner.refuse_if_open(stack, holds_stack=False)


def _in_use(reader: int) -> ProblemDetailError:
    return ProblemDetailError(409, "The backup is in use", f"Operation {reader} is restoring "
                              f"from it. Wait until it ends.", operation=reader)


# -- the prune ------------------------------------------------------------------------------------

def open_prune(stack: Stack, principal: str) -> Operation:
    """The caller holds the stack's lock, commits and queues."""
    _refuse_if_open(stack)
    places = db.session.execute(db.select(Target).filter(Target.id.in_(
        db.select(Backup.target_id).filter_by(stack_id=stack.id))).order_by(Target.name)
        ).scalars().all()
    if not places:
        raise ProblemDetailError(409, "Nothing to clean", f"{stack.name} has no backups.")
    # A restore into another stack does not lock this one, and what it reads may be moved. Both
    # lock the backups' rows, so one of the two sees the other.
    own = set(db.session.execute(db.select(Backup.id).filter_by(stack_id=stack.id)
                                 .order_by(Backup.id).with_for_update()).scalars())
    for backup, reader in usage.readers().items():
        if backup in own:
            raise _in_use(reader)
    applied = declared.applied(stack)
    # The one in use first: an old target that no longer answers stops the steps after it.
    places.sort(key=lambda place: applied is None or place.name != applied.target)
    steps = []
    for place in places:
        steps += [
            _action("forget-leftovers", place.name, f"{place.name}: forget what no backup needs",
                    target=place.id),
            _action("prune-repository", place.name, f"{place.name}: free the space",
                    target=place.id),
            _action("sweep-uploads", place.name, f"{place.name}: remove cut uploads",
                    target=place.id, older_than=_CUT_UPLOAD),
            _action("clear-records", place.name, f"{place.name}: delete the records of what "
                    f"is gone", target=place.id)]
    return _open("backup-prune", stack, steps, principal)


# -- deleting one ---------------------------------------------------------------------------------

def delete(backup_id: str, principal: str) -> dict:
    found = db.session.get(Backup, backup_id)
    if found is None:
        raise ProblemDetailError(404, "No such backup", backup_id)
    stack = backups.locked_stack(found.stack_id)
    _refuse_if_open(stack)
    # Locked as a restore locks it, so one of the two sees the other.
    backup = db.session.execute(
        db.select(Backup).filter_by(id=backup_id).with_for_update()
        .execution_options(populate_existing=True)).scalar_one_or_none()
    if backup is None:
        raise ProblemDetailError(404, "No such backup", backup_id)
    reader = usage.readers().get(backup.id)
    if reader is not None:
        raise _in_use(reader)
    others = db.session.execute(db.select(Backup.id).filter(
        Backup.stack_id == stack.id, Backup.target_id == backup.target_id,
        Backup.id != backup.id).limit(1)).first()
    params = {"backup": backup.id, "target": backup.target_id}
    steps = [_action("forget-backup", stack.name, "forget the backup", **params)]
    if others is None:
        # Nothing would prune this repository later: the weekly prune goes by the backups. And
        # no upload to it is running, because this operation is the stack's only one.
        steps += [_action("prune-repository", stack.name, "free the space", **params),
                  _action("sweep-uploads", stack.name, "remove cut uploads", **params,
                          older_than=0)]
    steps.append(_action("drop-record", stack.name, "delete its record", **params))
    backup.status, backup.error = "deleting", None
    operation = _open("backup-forget", stack, steps, principal, backup)
    db.session.commit()
    described = backups.describe(backup)
    runner.queue(operation)
    return described


# -- running --------------------------------------------------------------------------------------

def settle(operation: Operation) -> None:
    completed = operation.status == "completed"
    schedule.finish(operation, completed, operation.error)
    backup = db.session.get(Backup, operation.backup_id) if operation.backup_id else None
    if backup is not None and not completed:
        backup.error = operation.error


def run_operation(operation_id: int) -> str:
    """The job (domains/operations/runner.py)."""
    operation = db.session.get(Operation, operation_id)
    if operation is None:
        return "missing"
    with runner.held(operation_id) as ours:
        if not ours:
            return "locked"
        try:
            return _run(operation)
        finally:
            db.session.remove()


def _run(operation: Operation) -> str:
    # The steps name what they work on: by the last one the backup's record may be gone.
    stack = db.session.get(Stack, operation.stack_id)
    key = decrypt(backups.recovery_key_row().key_encrypted)
    places = {place.id: place for place in db.session.execute(db.select(Target)).scalars()}
    extras = {
        "stack": stack.id,
        "repository": lambda target: backups.repository(places[target], stack, key),
        "place": lambda target: backups.place(places[target], stack),
    }
    hidden = [key, *stacks.every_secret_value(stack.id),
              *(value for place in places.values() for value in targets.credentials(place))]
    return dispatcher.run(operation.id, actions=upkeep_actions.ACTIONS, incus=None,
                          extras=extras, settle=settle, secrets=hidden)
