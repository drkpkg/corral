"""
Verifying a backup by starting its stack from it (ADR 0020, "Verification" and "As built: step
5"): in a temporary copy, on a network that reaches nothing, next to the stack it came from. When
the ready probes of the copy pass, the backup is `verified`.

It is two operations, both on the `long` queue. `backup-verify` makes the copy and probes it.
`verify-clear` removes it, whatever the first one's end was, and is tried again by the clock until
nothing is left. Neither holds the stack: an apply can go on meanwhile.
"""

import time
from datetime import UTC, datetime

from domains.backups import copies, copying, isolation, schedule, verify_actions, verify_plan
from domains.backups import service as backups
from domains.backups import source as sources
from domains.backups.description import Unusable
from domains.backups.models import Backup, Verification, at_least
from domains.backups.port import EngineError
from domains.backups.spool import ACCEPT_SPOOL
from domains.cluster.connection import incus_for, registered_cluster
from domains.operations import dispatcher, runner
from domains.operations.models import OPEN, Operation, OperationStep
from domains.stacks import interpolation
from domains.stacks import service as stacks
from domains.stacks.models import Stack
from infrastructure.database import db
from infrastructure.incus import IncusError, IncusUnreachable, ScopeError
from shared.problem_details import ProblemDetailError

VERIFY, CLEAR = "backup-verify", copies.CLEAR


def _now():
    return datetime.now(UTC)


class Blocked(ProblemDetailError):
    """This backup cannot be verified by starting it. Reading it back may still do."""

    @property
    def why(self) -> str:
        return "; ".join(self.extra.get("problems") or [self.detail])


# -- opening --------------------------------------------------------------------------------------

def verify(backup_id: str, body: dict, principal: str) -> dict:
    """By hand, for any complete backup."""
    backup = db.session.get(Backup, backup_id)
    if backup is None:
        raise ProblemDetailError(404, "No such backup", backup_id)
    operation = open_verification(backups.locked_stack(backup.stack_id), backup_id, principal,
                                  body.get(ACCEPT_SPOOL) is True)
    db.session.commit()
    runner.queue(operation)
    return backups.describe(db.session.get(Backup, backup_id))


def _still_there() -> list[str]:
    """Of any stack: copies share one network, and the next one needs it to itself."""
    return [f"the temporary copy of an earlier verification of "
            f"{db.session.get(Stack, left.stack_id).name}, {isolation.copy_name(left.id)}, is "
            f"still on {left.member}; corral tries to remove it every "
            f"{int(copies.AGAIN.total_seconds()) // 60} minutes" for left in copies.left()]


def blockers(incus, stack: Stack, normalized: dict, largest: int, accept_spool: bool,
             verification: str) -> verify_plan.Checked:
    """Why no copy can be started now from a backup of this manifest. Raises IncusError or
    IncusUnreachable when Incus cannot say."""
    checked = verify_plan.check(incus, registered_cluster(), stack, normalized, verification,
                                largest, accept_spool)
    left = _still_there()
    if left:
        checked.problems += left
        checked.spool = None
    return checked


def open_verification(stack: Stack, backup_id: str, principal: str, accept_spool: bool = False,
                      deletion_id: str | None = None) -> Operation:
    """The caller holds the stack's lock, commits and queues. Raises `Blocked` for what is not a
    matter of waiting."""
    # Read again under the lock: it may have been deleted since the caller found it.
    backup = db.session.get(Backup, backup_id, populate_existing=True)
    if backup is None:
        raise ProblemDetailError(404, "No such backup", backup_id)
    refusal = backups.not_restorable(backup)
    if refusal:
        raise Blocked(409, "Not a complete backup", refusal)
    runner.refuse_if_open(stack, holds_stack=False)
    normalized = stacks.revision_of(stack, backup.revision).normalized
    verification = Verification(id=copies.new_id(), stack_id=stack.id, backup_id=backup.id,
                                revision=backup.revision, created_by=principal, volumes=[],
                                project=normalized["metadata"]["project"], member="")
    with incus_for(registered_cluster()) as incus:
        try:
            checked = blockers(incus, stack, normalized, max(v["bytes"] for v in backup.volumes),
                               accept_spool, verification.id)
            if checked.problems:
                raise Blocked(409, "Cannot be verified now",
                              f"{len(checked.problems)} problem(s)", problems=checked.problems,
                              spool=checked.spool)
            verification.member = checked.site.member
            verification.volumes = verify_plan.volumes(checked, backup)
            steps = verify_plan.steps(incus, checked, registered_cluster(), stack.name,
                                      verification.volumes)
        except (IncusError, IncusUnreachable, ScopeError) as error:
            raise ProblemDetailError(503, "Incus could not be read", str(error)) from None
        except interpolation.InterpolationError as error:
            raise Blocked(409, "Cannot be verified now", "1 problem(s)", problems=[str(error)],
                          spool=None) from None
    db.session.add(verification)
    db.session.flush()
    return _open(VERIFY, verification, steps, principal, backup_id=backup.id,
                 deletion_id=deletion_id)


def _open(kind: str, verification: Verification, steps: list[dict], principal: str,
          **about) -> Operation:
    operation = Operation(stack_id=verification.stack_id, verification_id=verification.id,
                          kind=kind, created_by=principal, **about)
    db.session.add(operation)
    db.session.flush()
    runner.add_steps(operation, steps)
    return operation


def _open_clear(verification: Verification, principal: str) -> Operation:
    stack = db.session.get(Stack, verification.stack_id)
    made = copying.of(stacks.revision_of(stack, verification.revision).normalized,
                      isolation.copy_name(verification.id))
    return _open(CLEAR, verification, verify_plan.removal(made.manifest, verification), principal)


def clear_left(now: datetime, principal: str) -> list[int]:
    """Try again to remove each copy whose removal did not end well. A stack with an operation
    open waits: that one may be what stops it. The operations it opened are committed and
    queued."""
    opened = []
    for left in [v.id for v in copies.left()]:
        verification = db.session.get(Verification, left)
        stack = backups.locked_stack(verification.stack_id)
        db.session.refresh(verification)
        last = copies.last_operation(verification)
        if (verification.removed_at is None and last.status not in OPEN
                and now - last.finished_at >= copies.AGAIN
                and runner.open_operation(stack.id) is None
                and runner.open_operation(stack.id, holds_stack=False) is None):
            opened.append(_open_clear(verification, principal).id)
        db.session.commit()
    for operation_id in opened:
        runner.queue(db.session.get(Operation, operation_id))
    return opened


# -- what each end says of the backup -------------------------------------------------------------

def _level(operation: Operation, verification: Verification, backup: Backup) -> None:
    """A level goes down only for what was seen of the backup itself."""
    if operation.status == "completed":
        backup.status, backup.readable_at, backup.verified_at = "verified", _now(), _now()
        backup.check_error = backup.verify_error = None
        return
    if verification.finding == verify_actions.DAMAGED:
        backup.status, backup.readable_at, backup.verified_at = "stored", None, None
        backup.check_error, backup.verify_error = operation.error, None
        return
    backup.verify_error = operation.error
    # An import ends well only when the bytes read back are the ones that were stored.
    whole = all(v.get("imported") for v in verification.volumes if v["restored"])
    if verification.finding == verify_actions.NOT_READY:
        backup.status, backup.verified_at = "readable", None
    if whole:
        backup.status = backup.status if at_least(backup.status, "readable") else "readable"
        backup.readable_at, backup.check_error = _now(), None


def settle(operation: Operation) -> None:
    verification = db.session.get(Verification, operation.verification_id)
    completed = operation.status == "completed"
    if operation.kind == CLEAR:
        if completed:
            verification.removed_at = _now()
        return
    verification.status, verification.error = operation.status, operation.error
    verification.finished_at = _now()
    _level(operation, verification, db.session.get(Backup, verification.backup_id))
    schedule.finish(operation, completed, operation.error)
    # In the same transaction, so a worker that dies here leaves it to be resumed.
    _open_clear(verification, operation.created_by)


# -- running --------------------------------------------------------------------------------------

def run_operation(operation_id: int) -> str:
    """The job (domains/operations/runner.py)."""
    operation = db.session.get(Operation, operation_id)
    if operation is None:
        return "missing"
    if operation.kind == VERIFY and operation.status in OPEN and _others_first(operation):
        return "waiting"
    with runner.held(operation_id) as ours:
        if not ours:
            return "locked"
        try:
            db.session.refresh(operation)
            if operation.status not in OPEN:
                return operation.status         # queued twice
            status = _run(operation)
            runner.queue_following(operation)
            return status
        finally:
            db.session.remove()


def _others_first(operation: Operation) -> bool:
    """Whether another copy is still to be removed. Its removal then goes before this one, which
    is queued again after it. They are queued in that order already, unless a worker died in the
    middle of the removal: its hold on it is waited for here."""
    removals, operation_id = copies.removals(), operation.id
    db.session.commit()
    if not removals:
        return False
    until = time.monotonic() + runner.LOCK_TTL + 5
    while any(map(runner.being_run, removals)) and time.monotonic() < until:
        time.sleep(1)
    for removal in reversed(removals):              # each goes before the one queued last
        runner.queue(db.session.get(Operation, removal))
    runner.queue(db.session.get(Operation, operation_id))
    return True


def _run(operation: Operation) -> str:
    verification = db.session.get(Verification, operation.verification_id)
    hidden = stacks.every_secret_value(verification.stack_id)
    extras = {"stack": verification.id, "copy_of": verification.stack_id,
              "revision": verification.revision}
    if operation.kind == VERIFY:
        source = sources.of(db.session.get(Backup, verification.backup_id))
        described = sources.Once(source)
        extras |= {"repository": source.repository, "described": described,
                   "secrets": lambda: described().secrets}
        hidden += [*source.credentials(), source.recovery_key]
        try:
            # The copy gets the backup's secrets, which may not be the stack's any more.
            hidden += described().secrets.values()
        except (EngineError, Unusable) as error:
            # The first step says so, and is the last: also when an earlier run got past it.
            extras["repository"] = sources.unread(error)
            _ask_again(operation, "read-description")
    with incus_for(registered_cluster()) as incus:
        return dispatcher.run(operation.id, actions=verify_actions.ACTIONS, incus=incus,
                              extras=extras, settle=settle, secrets=hidden)


def _ask_again(operation: Operation, action: str) -> None:
    db.session.execute(db.update(OperationStep).filter_by(
        operation_id=operation.id, action=action).values(status="pending"))
    db.session.commit()
