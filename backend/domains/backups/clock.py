"""
The clock of the schedule (ADR 0020, "Schedule and retention"). `corral-worker.service` runs one
(backend/worker.py), and every turn asks the same questions of the database, so a turn that was
cut, or a second clock, starts nothing twice.

A run that is due and cannot start waits in its row, with the reason, and never in the queue: an
operation that is queued already holds its stack against an apply.
"""

import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from domains.backups import declared, due, schedule, targets, upkeep, verify
from domains.backups import service as backups
from domains.backups.models import Backup, ScheduledRun
from domains.backups.schedule import BACKUP, CHECK, PRUNE
from domains.operations import runner
from domains.operations.models import Operation
from domains.stacks.models import Stack
from infrastructure.database import db
from infrastructure.queue import LONG
from shared.problem_details import ProblemDetailError

log = logging.getLogger(__name__)

TURN = 20                       # seconds between two turns
PRINCIPAL = "schedule"
_ORDER = (BACKUP, PRUNE, CHECK)
_AGAIN = timedelta(seconds=60)  # before a run that was refused is tried again


# -- starting one ---------------------------------------------------------------------------------
# Each adds an operation for a stack whose lock the clock holds, and commits nothing.

def _declared(stack: Stack) -> declared.Declared:
    wanted = None if stack.status == "deleted" else declared.applied(stack)
    if wanted is None:          # since this turn read the stacks; the next one drops the run
        raise ProblemDetailError(409, "Nothing is scheduled", "The stack changed.")
    return wanted


def _backup(stack: Stack, run: ScheduledRun) -> Operation:
    target = targets.find(_declared(stack).target)
    return backups.open_backup(stack, target, PRINCIPAL, scheduled_for=run.due_at)


def _check(stack: Stack, run: ScheduledRun) -> Operation:
    """Bring the newest backup to the level that is asked for. When it cannot be started, which
    waiting would not change, it is read back, and the backup says why it is no more than that."""
    wanted, newest = _declared(stack), backups.newest(stack)
    if newest is None:
        raise ProblemDetailError(409, "Nothing to check", "This stack has no complete backup yet.")
    if wanted.restore:
        try:
            return verify.open_verification(stack, newest.id, PRINCIPAL,
                                            wanted.accept_unknown_spool)
        except verify.Blocked as error:
            newest.verify_error = error.why
    return backups.open_check(stack, newest.id, PRINCIPAL)


def _prune(stack: Stack, run: ScheduledRun) -> Operation:
    return upkeep.open_prune(stack, PRINCIPAL)


_OPENERS: dict[str, Callable[[Stack, ScheduledRun], Operation]] = {
    BACKUP: _backup, CHECK: _check, PRUNE: _prune}


def _wanted() -> dict[tuple[str, str], str]:
    """(stack id, kind) -> its cron expression."""
    found = {}
    for id_, (_, wanted) in declared.every_applied().items():
        found.update({(id_, kind): when for kind, when in due.expressions(wanted).items()})
    # A deleted stack's backups stay on their targets, and are looked after like the others.
    for id_ in db.session.execute(db.select(Backup.stack_id).distinct()).scalars():
        found[id_, PRUNE] = schedule.PRUNE_AT
    return found


class Clock:
    def __init__(self):
        # run id -> when it was refused last. `tried_at` cannot say it: every turn that looks at
        # a run sets that.
        self._refusals: dict[int, datetime] = {}

    def turn(self, now: datetime) -> None:
        # Nothing starts while an operation is open there, so one that no worker will ever run
        # would stop the schedule of every stack.
        lost = [*runner.queue_lost(LONG), *runner.queue_lost_handovers(LONG)]
        if lost:
            log.warning("queued again: operations %s, which no worker had", lost)
        try:
            verify.clear_left(now, PRINCIPAL)
        except Exception:   # noqa: BLE001 - a copy that stays must not stop the schedule
            db.session.rollback()
            log.exception("a temporary copy that was left could not be looked at")
        # Read before what is wanted, so that a row an apply writes in between is not dropped.
        waiting = db.session.execute(db.select(
            ScheduledRun.id, ScheduledRun.stack_id, ScheduledRun.kind)
            .filter_by(status="waiting")).all()
        wanted = _wanted()
        db.session.execute(db.delete(ScheduledRun).filter(
            ScheduledRun.status == "waiting",
            ScheduledRun.id.in_([id_ for id_, *key in waiting if tuple(key) not in wanted])))
        db.session.commit()
        for (stack_id, kind), expression in wanted.items():
            try:
                due.keep_one_waiting(stack_id, kind, expression, now)
                db.session.commit()
            except Exception:   # noqa: BLE001 - one stack's row must not stop the others
                db.session.rollback()
                log.exception("the next %s of stack %s could not be set", kind, stack_id)
        self._start_one(now)

    # -- starting ---------------------------------------------------------------------------------

    def _start_one(self, now: datetime) -> None:
        overdue = sorted(db.session.execute(db.select(ScheduledRun).filter(
            ScheduledRun.status == "waiting", ScheduledRun.due_at <= now)).scalars(),
            key=lambda run: (run.due_at, _ORDER.index(run.kind), run.id))
        busy = runner.open_on(LONG) if overdue else None
        if busy is not None:
            stack = db.session.get(Stack, busy.stack_id)
            for run in overdue:
                run.tried_at = now
                if not run.refused:         # what refuses it is still the thing to tell
                    run.operation_id = busy.id
                    run.reason = (f"Operation {busy.id} ({busy.kind} of {stack.name}) is "
                                  f"{busy.status}, and one runs at a time.")
            db.session.commit()
            return
        self._refusals = {run.id: self._refusals[run.id] for run in overdue
                          if run.id in self._refusals}
        ready = [run.id for run in overdue if not self._just_refused(run.id, now)]
        db.session.commit()
        for run_id in ready:
            if self._start(run_id, now):
                return

    def _just_refused(self, run_id: int, now: datetime) -> bool:
        at = self._refusals.get(run_id)
        return at is not None and timedelta(0) <= now - at < _AGAIN

    def _start(self, run_id: int, now: datetime) -> bool:
        try:
            run = db.session.execute(
                db.select(ScheduledRun).filter_by(id=run_id, status="waiting")
                .with_for_update(skip_locked=True)
                .execution_options(populate_existing=True)).scalar_one_or_none()
            if run is None:
                return False
            operation = _OPENERS[run.kind](backups.locked_stack(run.stack_id), run)
            run.status, run.started_at, run.tried_at = "running", now, now
            run.operation_id, run.reason, run.refused = operation.id, None, False
            db.session.commit()
        except ProblemDetailError as error:
            self._refused(run_id, now, f"{error.title}: {error.detail or error.status}",
                          error.extra.get("operation"))
            return False
        except Exception as error:  # noqa: BLE001 - it is told on the stack, and tried again
            log.exception("run %s could not start", run_id)
            self._refused(run_id, now, f"internal error ({type(error).__name__}); see the "
                                       f"worker's log", None)
            return False
        runner.queue(operation)     # when Redis does not answer, the next turn finds it lost
        return True

    def _refused(self, run_id: int, now: datetime, reason: str, operation: int | None) -> None:
        """With an operation it only waits for its turn. Without one somebody has to act."""
        db.session.rollback()
        if operation is None:
            self._refusals[run_id] = now
        run = db.session.get(ScheduledRun, run_id)
        if run is not None:
            run.reason, run.tried_at = reason, now
            run.operation_id, run.refused = operation, operation is None
            db.session.commit()
