"""
The rows that say when a stack's next backup, check and prune are due (ADR 0020, "Schedule and
retention"). The clock keeps them on every turn (domains/backups/clock.py), and an apply writes
the first ones itself: a schedule is in force from the apply, also when the worker that keeps the
clock stops before its next turn (lab, 2026-12-23).
"""

from datetime import datetime

from sqlalchemy.dialects.postgresql import insert

from domains.backups import declared, schedule
from domains.backups.models import ScheduledRun
from domains.backups.schedule import BACKUP, CHECK
from domains.stacks.models import Stack
from infrastructure import host_time
from infrastructure.database import db
from shared import cron

_REMEMBERED = 30                # ended runs of each stack and kind


def expressions(wanted: declared.Declared) -> dict[str, str]:
    """The kinds a manifest schedules, and when."""
    return {BACKUP: wanted.schedule, CHECK: wanted.check_schedule}


def keep_one_waiting(stack_id: str, kind: str, expression: str, now: datetime) -> None:
    """The caller commits."""
    zone = host_time.zone()
    run = db.session.execute(
        db.select(ScheduledRun).filter_by(stack_id=stack_id, kind=kind, status="waiting")
        .with_for_update(skip_locked=True)).scalar_one_or_none()
    if run is None:
        _add(stack_id, kind, cron.next_after(expression, now, zone))
    elif run.due_at > now:
        # Another time when the schedule changed, or the host's zone.
        _move(run, cron.next_after(expression, now, zone))
    else:
        latest = cron.latest_until(expression, now, zone)
        if latest is not None and latest > run.due_at:
            if run.reason is None:
                _move(run, latest)          # nothing tried it: corral was down
            else:
                run.status, run.finished_at = "missed", now
                db.session.flush()
                _add(stack_id, kind, latest)


def record(stack: Stack, now: datetime) -> None:
    """The waiting rows of what this stack's applied revision schedules, and of nothing else.
    The caller has the stack's row and commits. A row that the clock is starting is left to it:
    it waits for the stack, and this would wait for it."""
    wanted = declared.applied(stack)
    asked = expressions(wanted) if wanted else {}
    for run in db.session.execute(db.select(ScheduledRun).filter(
            ScheduledRun.stack_id == stack.id, ScheduledRun.status == "waiting",
            ScheduledRun.kind.in_((BACKUP, CHECK)))
            .with_for_update(skip_locked=True)).scalars():
        if run.kind not in asked:
            db.session.delete(run)
    db.session.flush()
    for kind, expression in asked.items():
        keep_one_waiting(stack.id, kind, expression, now)


def _add(stack_id: str, kind: str, due_at: datetime | None) -> None:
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


def _move(run: ScheduledRun, due_at: datetime | None) -> None:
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
