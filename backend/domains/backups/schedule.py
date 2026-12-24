"""
The due times of a stack's backups, checks and prunes (ADR 0020, "Schedule and retention"): how a
run follows its operation, and what the API shows. domains/backups/clock.py starts them.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from domains.backups import copies, copying, declared
from domains.backups.declared import Declared
from domains.backups.models import Backup, ScheduledRun
from domains.operations.models import OPEN, Operation
from domains.stacks.models import Stack
from infrastructure import host_time
from infrastructure.database import db
from shared import cron

BACKUP, CHECK, PRUNE = "backup", "check", "prune"
PRUNE_AT = "0 4 * * 0"
ENDED = ("completed", "failed", "missed")
_SHOWN = 10
# How late a backup may start before the stack says so.
_LATE = timedelta(minutes=10)


def _now() -> datetime:
    return datetime.now(UTC)


# -- following an operation -----------------------------------------------------------------------

def _run_of(operation: Operation) -> ScheduledRun | None:
    """None when somebody asked for it by hand."""
    return db.session.execute(db.select(ScheduledRun).filter_by(
        operation_id=operation.id, status="running")).scalar_one_or_none()


def follow(operation: Operation, following: Operation) -> None:
    """The run goes on in the operation that this one opened as it completed."""
    run = _run_of(operation)
    if run is not None:
        run.operation_id = following.id


def finish(operation: Operation, completed: bool, reason: str | None) -> None:
    run = _run_of(operation)
    if run is not None:
        run.status = "completed" if completed else "failed"
        run.reason, run.finished_at = reason, _now()


# -- what the API shows ---------------------------------------------------------------------------

def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def time_zone() -> str:
    return host_time.zone().key


def _next(expression: str, now: datetime) -> str | None:
    return _iso(cron.next_after(expression, now, host_time.zone()))


def _describe(run: ScheduledRun | None, backup: str | None) -> dict | None:
    return run and {
        "due_at": _iso(run.due_at), "status": run.status, "reason": run.reason,
        "started_at": _iso(run.started_at), "finished_at": _iso(run.finished_at),
        "operation": run.operation_id, "backup": None if run.status == "missed" else backup}


class _Runs:
    """The runs of some stacks, newest first, with the backup each one's operation names. Newest
    by their ids: a run made while the host's clock was ahead has a due time that is not.
    `newest`: only the last one of each stack and kind that ended, that runs and that waits."""

    def __init__(self, stack_ids: Iterable[str], *, newest: bool = False):
        self._of: dict[tuple[str, str], list[tuple[ScheduledRun, str | None]]] = {}
        query = (db.select(ScheduledRun, Operation.backup_id)
                 .outerjoin(Operation, Operation.id == ScheduledRun.operation_id)
                 .filter(ScheduledRun.stack_id.in_(list(stack_ids))))
        if newest:
            stage = db.case((ScheduledRun.status.in_(ENDED), "ended"), else_=ScheduledRun.status)
            each = (ScheduledRun.stack_id, ScheduledRun.kind, stage)
            query = query.distinct(*each).order_by(*each, ScheduledRun.id.desc())
        else:
            query = query.order_by(ScheduledRun.id.desc())
        for run, backup in db.session.execute(query):
            self._of.setdefault((run.stack_id, run.kind), []).append((run, backup))

    def ended(self, stack_id: str, kind: str) -> list[dict]:
        return [_describe(run, backup) for run, backup in self._of.get((stack_id, kind), ())
                if run.status in ENDED]

    def last(self, stack_id: str, kind: str) -> dict | None:
        return next(iter(self.ended(stack_id, kind)), None)

    def one(self, stack_id: str, kind: str, status: str) -> ScheduledRun | None:
        return next((run for run, _ in self._of.get((stack_id, kind), ())
                     if run.status == status), None)


@dataclass(frozen=True)
class _Looked:
    """What is known of a stack's backups, apart from its schedule."""
    check: Operation | None = None      # the newest that ended, by hand or not, of either kind
    unreadable: bool = False            # ... and it could not read its backup back
    newest: Backup | None = None        # the newest complete backup
    copy: Operation | None = None       # what last tried to remove a copy that is left


def _looked(stack_ids: Iterable[str], now: datetime) -> dict[str, _Looked]:
    ids = list(stack_ids)
    checks = {check.stack_id: (check, error) for check, error in db.session.execute(
        db.select(Operation, Backup.check_error)
        .outerjoin(Backup, Backup.id == Operation.backup_id)
        .filter(Operation.kind.in_(("backup-check", "backup-verify")),
                Operation.status.not_in(OPEN), Operation.stack_id.in_(ids))
        .distinct(Operation.stack_id).order_by(Operation.stack_id, Operation.id.desc()))}
    newest = {backup.stack_id: backup for backup in db.session.execute(
        db.select(Backup).filter(Backup.stack_id.in_(ids), Backup.description.is_not(None),
                                 Backup.status != "deleting")
        .distinct(Backup.stack_id)
        .order_by(Backup.stack_id, Backup.created_at.desc())).scalars()}
    left = copies.told(now)
    found = {}
    for id_ in ids:
        check, error = checks.get(id_, (None, None))
        found[id_] = _Looked(
            check, check is not None and check.status != "completed"
            and (check.kind == "backup-check" or error is not None),
            newest.get(id_),
            copies.last_operation(left[id_]) if id_ in left else None)
    return found


def _attention(last: dict | None, waiting: ScheduledRun | None, wanted: Declared,
               looked: _Looked, now: datetime) -> dict | None:
    """Why somebody should look at this stack's backups. One by hand clears neither of the
    first two: they are about the schedule."""
    def of(kind, reason, at, operation):
        return {"kind": kind, "reason": reason or "", "at": at, "operation": operation}
    if last and last["status"] == "failed":
        return of("failed", last["reason"], last["finished_at"], last["operation"])
    if waiting is not None and waiting.due_at < now - _LATE:
        if waiting.tried_at is None or waiting.tried_at < now - _LATE:
            return of("not-started", "Nothing has tried to start it: corral-worker.service, "
                      "which keeps the schedule, may be stopped.", _iso(waiting.due_at), None)
        if waiting.refused:
            return of("not-started", waiting.reason, _iso(waiting.due_at), waiting.operation_id)
    if last and last["status"] == "missed":
        return of("not-started", last["reason"], last["due_at"], last["operation"])
    check, newest, copy = looked.check, looked.newest, looked.copy
    if looked.unreadable:
        return of("unreadable", check.error, _iso(check.finished_at), check.id)
    if wanted.restore and newest is not None and newest.verify_error:
        about = check if check is not None and check.backup_id == newest.id else None
        return of("unverified", newest.verify_error, _iso(about and about.finished_at),
                  about and about.id)
    if copy is not None:
        return of("copy-left", copy.error, _iso(copy.finished_at), copy.id)
    return None


def _state(stack_id: str, wanted: Declared, runs: _Runs, looked: _Looked,
           now: datetime) -> dict:
    running = runs.one(stack_id, BACKUP, "running")
    waiting = runs.one(stack_id, BACKUP, "waiting")
    if waiting is not None and waiting.due_at > now:
        waiting = None                      # that is only the next one
    last = runs.last(stack_id, BACKUP)
    return {
        "schedule": wanted.schedule, "target": wanted.target, "time_zone": time_zone(),
        "next_at": _next(wanted.schedule, now),
        "running": running and {"due_at": _iso(running.due_at),
                                "operation": running.operation_id},
        "waiting": waiting and {"due_at": _iso(waiting.due_at), "reason": waiting.reason,
                                "refused": waiting.refused, "operation": waiting.operation_id},
        "last": last, "attention": _attention(last, waiting, wanted, looked, now),
    }


def summaries(now: datetime | None = None) -> dict[str, dict]:
    """stack id -> its state, for the live stacks whose applied manifest declares backups."""
    now, applied = now or _now(), declared.every_applied()
    runs, looked = _Runs(applied, newest=True), _looked(applied, now)
    return {id_: _state(id_, wanted, runs, looked[id_], now)
            for id_, (_, wanted) in applied.items()}


def copies_left(now: datetime | None = None) -> list[dict]:
    """The copies `copies.told` speaks of whose stack has no state that could: it was deleted, or
    declares no backups any more."""
    applied, found = declared.every_applied(), []
    for stack_id, copy in copies.told(now or _now()).items():
        if stack_id not in applied:
            stack = db.session.get(Stack, stack_id)
            found.append({"stack": stack.name, "stack_deleted": stack.status == "deleted",
                          **copies.describe(copy)})
    return found


def _uncopiable(stack: Stack) -> list[str]:
    """Why its backups cannot be started in a copy, whatever the cluster has free."""
    return list(copying.of(declared.applied_manifest(stack), stack.name).problems)


def of_stack(stack: Stack, now: datetime | None = None) -> dict:
    """`schedule`: what the applied manifest declares and how it goes, or None. `runs`: the last
    backups the schedule asked for."""
    now, wanted, runs = now or _now(), declared.applied(stack), _Runs([stack.id])
    recent = runs.ended(stack.id, BACKUP)[:_SHOWN]
    if wanted is None:
        return {"schedule": None, "runs": recent}
    pruned = db.session.execute(
        db.select(Backup.id).filter_by(stack_id=stack.id).limit(1)).first() is not None
    return {"runs": recent, "schedule": {
        **_state(stack.id, wanted, runs, _looked([stack.id], now)[stack.id], now),
        "retention": wanted.retention, "pre": list(wanted.pre),
        "check": {"schedule": wanted.check_schedule, "next_at": _next(wanted.check_schedule, now),
                  "last": runs.last(stack.id, CHECK)},
        "verify": {"level": wanted.level, "before_delete": wanted.before_delete,
                   "blocked": _uncopiable(stack) if wanted.restore else []},
        "prune": {"next_at": _next(PRUNE_AT, now) if pruned else None,
                  "last": runs.last(stack.id, PRUNE)},
    }}
