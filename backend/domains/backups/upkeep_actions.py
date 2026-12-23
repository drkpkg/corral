"""
The steps that let go of backups (ADR 0020, "Schedule and retention"): retention after a backup,
the weekly prune, and the deletion of one by hand.

A backup goes in an order that a cut leaves safe. It becomes `deleting`, so nothing restores from
it; its snapshots are forgotten; its record is deleted. What stops halfway stays `deleting`, and
the next retention or prune goes on with it.

The weekly prune finds a repository by the records of its backups. So the last record goes only
after the repository was pruned.
"""

from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime, timedelta
from functools import wraps

from domains.backups import declared, retention, usage
from domains.backups.models import Backup, Target
from domains.backups.port import (
    BackupEngine,
    EngineError,
    NoRepository,
    Snapshot,
    TargetError,
)
from domains.operations.dispatcher import StepContext, StepResult, failed, succeeded
from domains.stacks.actions import Action
from domains.stacks.models import Stack
from infrastructure import host_time
from infrastructure.database import db

_FAILURES_SHOWN = timedelta(days=30)


def _now() -> datetime:
    return datetime.now(UTC)


def _reported(step: Callable[[StepContext], StepResult]) -> Callable[[StepContext], StepResult]:
    @wraps(step)
    def run(ctx: StepContext) -> StepResult:
        try:
            return step(ctx)
        except (EngineError, TargetError) as error:
            return failed(str(error))
    return run


def _backups(stack_id: str, target_id: int, *where) -> list[Backup]:
    return db.session.execute(db.select(Backup).filter(
        Backup.stack_id == stack_id, Backup.target_id == target_id, *where)
        .order_by(Backup.created_at)).scalars().all()


def _snapshots(ctx: StepContext, engine: BackupEngine, stack_id: str,
               target_id: int) -> list[Snapshot]:
    expected = usage.repository_expected(stack_id, target_id)
    db.session.commit()                     # no transaction stays open while restic works
    try:
        return engine.snapshots(ctx.remaining())
    except NoRepository:
        if expected:
            raise EngineError(usage.GONE) from None
        return []                           # nothing was ever stored


def _forget(ctx: StepContext, engine: BackupEngine, stack_id: str, target_id: int,
            backups: list[Backup]) -> None:
    """By their tag and not by what their records name: a step that was killed and run again
    stored its volume twice."""
    ids = {backup.id for backup in backups}
    if not ids:
        return
    try:
        found = [s.id for s in _snapshots(ctx, engine, stack_id, target_id)
                 if retention.backup_of(s) in ids]
        if found:
            engine.forget(found, ctx.remaining())
    except EngineError as error:
        for backup in backups:
            backup.error = ctx.redact(f"it could not be deleted from the target: {error}")
        db.session.commit()
        raise


# -- retention, after a backup --------------------------------------------------------------------

def _expired(stack_id: str, target_id: int, policy: dict) -> list[str]:
    zone, needed = host_time.zone(), usage.needed()
    return retention.expired([retention.Candidate(
        id=backup.id, taken=backup.created_at,
        at=(backup.scheduled_for or backup.created_at).astimezone(zone),
        scheduled=backup.scheduled_for is not None,
        # The backup being taken is still `running`, and is complete once it is described.
        level=backup.status if backup.status in retention.LEVELS else retention.LEVELS[0],
        used=backup.id in needed)
        for backup in _backups(stack_id, target_id) if backup.completed], policy)


def _mark(ids: list[str]) -> None:
    """A restore locks its backup's record before it starts to read from it. So with these
    locked, a restore either shows in `needed` or will find its backup `deleting`."""
    locked = db.session.execute(
        db.select(Backup).filter(Backup.id.in_(ids)).order_by(Backup.id).with_for_update()
        .execution_options(populate_existing=True)).scalars().all()
    needed = usage.needed()
    for backup in locked:
        if backup.completed and backup.id not in needed:
            backup.status = "deleting"
    db.session.commit()


@_reported
def forget_old(ctx: StepContext) -> StepResult:
    backup = db.session.get(Backup, ctx.extras["backup"])
    stack, target = db.session.get(Stack, backup.stack_id), db.session.get(Target,
                                                                           backup.target_id)
    policy = declared.applied(stack)        # as it is now: an apply may have changed it
    if policy is None or policy.target != target.name:
        return succeeded("the applied manifest keeps no backups on this target any more")
    stack_id, target_id = stack.id, target.id
    _mark(_expired(stack_id, target_id, policy.retention))
    with ctx.extras["repository"]() as engine:
        going = _backups(stack_id, target_id, Backup.status == "deleting")
        _forget(ctx, engine, stack_id, target_id, going)
    for backup in going:
        db.session.delete(backup)
    db.session.commit()
    return succeeded(f"{len(going)} old backup(s) deleted" if going
                     else "no backup is old enough")


# -- the weekly prune -----------------------------------------------------------------------------

def _record(backup: Backup) -> retention.Record:
    return retention.Record(
        completed=backup.completed, running=backup.status == "running",
        named=frozenset([v.get("stored") for v in backup.volumes] + [backup.description]))


@_reported
def forget_leftovers(ctx: StepContext) -> StepResult:
    stack_id, target_id = ctx.extras["stack"], ctx.step.params["target"]
    with ctx.extras["repository"](target_id) as engine:
        going = _backups(stack_id, target_id, Backup.status == "deleting")
        _forget(ctx, engine, stack_id, target_id, going)
        records = {b.id: _record(b) for b in _backups(stack_id, target_id)}
        unneeded = retention.leftovers(_snapshots(ctx, engine, stack_id, target_id), records)
        if unneeded:
            engine.forget(unneeded, ctx.remaining())
    return succeeded(f"{len(going)} deleted backup(s) and {len(unneeded)} snapshot(s) of no "
                     f"backup forgotten")


@_reported
def prune_repository(ctx: StepContext) -> StepResult:
    with ctx.extras["repository"](ctx.step.params["target"]) as engine:
        return succeeded(f"{engine.prune(ctx.remaining())} bytes freed")


@_reported
def sweep_uploads(ctx: StepContext) -> StepResult:
    with closing(ctx.extras["place"](ctx.step.params["target"])) as place:
        swept = place.sweep(ctx.step.params["older_than"], ctx.remaining())
    return succeeded(f"{swept.removed} unfinished upload(s) removed" + (
        f", {swept.kept} left: recent, or of unknown age" if swept.kept else ""))


def clear_records(ctx: StepContext) -> StepResult:
    """Of the backups whose snapshots this operation's first step forgot: nothing else becomes
    `deleting` while it is open. And of old failures of the schedule. A failed backup by hand
    stays until an admin deletes it."""
    where = ctx.extras["stack"], ctx.step.params["target"]
    going = [*_backups(*where, Backup.status == "deleting"),
             *_backups(*where, Backup.scheduled_for.is_not(None),
                       Backup.status.in_(("failed", "unknown")),
                       Backup.created_at < _now() - _FAILURES_SHOWN)]
    for backup in going:
        db.session.delete(backup)
    db.session.commit()
    return succeeded(f"{len(going)} record(s) deleted")


# -- one by hand ----------------------------------------------------------------------------------

@_reported
def forget_backup(ctx: StepContext) -> StepResult:
    backup = db.session.get(Backup, ctx.step.params["backup"])
    if backup is None:
        return succeeded("its record is gone already")
    stack_id, target_id = backup.stack_id, backup.target_id
    with ctx.extras["repository"](target_id) as engine:
        _forget(ctx, engine, stack_id, target_id, [backup])
    return succeeded("the target keeps nothing of it")


def drop_record(ctx: StepContext) -> StepResult:
    backup = db.session.get(Backup, ctx.step.params["backup"])
    if backup is not None:
        db.session.delete(backup)
        db.session.commit()
    return succeeded("corral has no record of it any more")


_HOURS = 3600
FORGET_OLD = Action("forget-old", 1800, forget_old)
ACTIONS = {action.name: action for action in (
    Action("forget-leftovers", 1800, forget_leftovers),
    Action("prune-repository", 12 * _HOURS, prune_repository),
    Action("sweep-uploads", 1800, sweep_uploads),
    Action("clear-records", 60, clear_records),
    Action("forget-backup", 1800, forget_backup),
    Action("drop-record", 60, drop_record),
)}
