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

from sqlalchemy.dialects.postgresql import insert

from domains.backups import declared, schedule, targets, upkeep
from domains.backups import service as backups
from domains.backups.models import Backup, ScheduledRun
from domains.backups.schedule import BACKUP, CHECK, PRUNE
from domains.operations import runner
from domains.operations.models import Operation
from domains.stacks.models import Stack
from infrastructure import host_time
from infrastructure.database import db
from infrastructure.queue import LONG
from shared import cron
from shared.problem_details import ProblemDetailError

log = logging.getLogger(__name__)

TURN = 20                       # seconds between two turns
PRINCIPAL = "schedule"
_ORDER = (BACKUP, PRUNE, CHECK)
_AGAIN = timedelta(seconds=60)  # before a run that was refused is tried again
_REMEMBERED = 30                # ended runs of each stack and kind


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
    _declared(stack)
    newest = backups.newest(stack)
    if newest is None:
        raise ProblemDetailError(409, "Nothing to check", "This stack has no complete backup yet.")
    return backups.open_check(stack, newest.id, PRINCIPAL)


def _prune(stack: Stack, run: ScheduledRun) -> Operation:
    return upkeep.open_prune(stack, PRINCIPAL)


_OPENERS: dict[str, Callable[[Stack, ScheduledRun], Operation]] = {
    BACKUP: _backup, CHECK: _check, PRUNE: _prune}


def _wanted() -> dict[tuple[str, str], str]:
    """(stack id, kind) -> its cron expression."""
    found = {}
    for id_, (_, wanted) in declared.every_applied().items():
        found[id_, BACKUP], found[id_, CHECK] = wanted.schedule, wanted.check_schedule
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
        lost = runner.queue_lost(LONG)
        if lost:
            log.warning("queued again: operations %s, which no worker had", lost)
        wanted = _wanted()
        self._drop_unwanted(wanted)
        for (stack_id, kind), expression in wanted.items():
            try:
                self._keep_one_waiting(stack_id, kind, expression, now)
            except Exception:   # noqa: BLE001 - one stack's row must not stop the others
                db.session.rollback()
                log.exception("the next %s of stack %s could not be set", kind, stack_id)
        self._start_one(now)

    # -- the rows ---------------------------------------------------------------------------------

    def _drop_unwanted(self, wanted) -> None:
        for run in db.session.execute(
                db.select(ScheduledRun).filter_by(status="waiting")).scalars():
            if (run.stack_id, run.kind) not in wanted:
                db.session.delete(run)
        db.session.commit()

    def _keep_one_waiting(self, stack_id: str, kind: str, expression: str,
                          now: datetime) -> None:
        zone = host_time.zone()
        run = db.session.execute(
            db.select(ScheduledRun).filter_by(stack_id=stack_id, kind=kind, status="waiting")
            .with_for_update(skip_locked=True)).scalar_one_or_none()
        if run is None:
            self._add(stack_id, kind, cron.next_after(expression, now, zone))
        elif run.due_at > now:
            # Another time when the schedule changed, or the host's zone.
            self._move(run, cron.next_after(expression, now, zone))
        else:
            latest = cron.latest_until(expression, now, zone)
            if latest is not None and latest > run.due_at:
                if run.reason is None:
                    self._move(run, latest)     # nothing tried it: corral was down
                else:
                    run.status, run.finished_at = "missed", now
                    db.session.flush()
                    self._add(stack_id, kind, latest)
        db.session.commit()

    def _add(self, stack_id: str, kind: str, due_at: datetime | None) -> None:
        if due_at is None:
            return
        db.session.execute(insert(ScheduledRun).values(
            stack_id=stack_id, kind=kind, due_at=due_at, status="waiting", refused=False)
            .on_conflict_do_nothing())
        ended = db.select(ScheduledRun.id).filter(
            ScheduledRun.stack_id == stack_id, ScheduledRun.kind == kind,
            ScheduledRun.status.in_(schedule.ENDED)).order_by(ScheduledRun.id.desc())
        db.session.execute(db.delete(ScheduledRun).filter(
            ScheduledRun.id.in_(ended.offset(_REMEMBERED))))

    def _move(self, run: ScheduledRun, due_at: datetime | None) -> None:
        # What was tried and refused was another due time, or this one by a clock that was ahead.
        run.reason, run.refused, run.tried_at, run.operation_id = None, False, None, None
        if due_at == run.due_at:
            return
        ran = db.session.execute(db.select(ScheduledRun.id).filter_by(
            stack_id=run.stack_id, kind=run.kind, due_at=due_at)).first()
        if due_at is None or ran is not None:
            db.session.delete(run)
        else:
            run.due_at = due_at

    # -- starting ---------------------------------------------------------------------------------

    def _start_one(self, now: datetime) -> None:
        due = sorted(db.session.execute(db.select(ScheduledRun).filter(
            ScheduledRun.status == "waiting", ScheduledRun.due_at <= now)).scalars(),
            key=lambda run: (run.due_at, _ORDER.index(run.kind), run.id))
        busy = runner.open_on(LONG) if due else None
        if busy is not None:
            stack = db.session.get(Stack, busy.stack_id)
            for run in due:
                run.tried_at = now
                if not run.refused:         # what refuses it is still the thing to tell
                    run.operation_id = busy.id
                    run.reason = (f"Operation {busy.id} ({busy.kind} of {stack.name}) is "
                                  f"{busy.status}, and one runs at a time.")
            db.session.commit()
            return
        self._refusals = {run.id: self._refusals[run.id] for run in due
                          if run.id in self._refusals}
        ready = [run.id for run in due if not self._just_refused(run.id, now)]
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
