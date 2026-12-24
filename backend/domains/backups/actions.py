"""
The steps of taking a backup and of reading one back (ADR 0020, "Taking one"). They converge like
a stack's (domains/stacks/actions.py): run again, a step redoes only what is not certain.

A copy is a volume with `user.corral.stack` and `user.corral.backup`: it belongs to the stack, so
deleting the stack removes it, and a plan never takes it for the stack's own volume.
"""

from collections.abc import Callable, Iterator
from contextlib import closing

from domains.backups import archive, description, room, usage
from domains.backups.models import Backup
from domains.backups.port import Damaged, EngineError, NoRepository, Stored
from domains.backups.rewrite import IDMAP
from domains.operations.dispatcher import (
    StepContext,
    StepResult,
    failed,
    outcome_result,
    succeeded,
    unknown,
)
from domains.stacks.actions import Action
from domains.stacks.observe import everything
from infrastructure.database import db
from infrastructure.incus import IncusUnreachable, NotFound, Outcome, Owner
from infrastructure.incus.ownership import BACKUP_KEY, STACK_KEY

SNAPSHOT_PREFIX = "corral-backup-"
_CHUNK = 1 << 20


def snapshot_name(backup_id: str) -> str:
    return SNAPSHOT_PREFIX + backup_id[:8]


def _backup(ctx: StepContext) -> Backup:
    return db.session.get(Backup, ctx.extras["backup"])


def _volume(ctx: StepContext) -> dict:
    return _backup(ctx).volumes[ctx.step.params["index"]]


def _scope(incus, volume: dict):
    return incus.scope(volume["project"], target=volume["member"])


def _update(ctx: StepContext, **values) -> None:
    backup, index = _backup(ctx), ctx.step.params["index"]
    volumes = [dict(v) for v in backup.volumes]     # a new list: JSON columns are not watched
    volumes[index].update(values)
    backup.volumes = volumes
    db.session.commit()


# -- freezing the volumes -------------------------------------------------------------------------

def _copies(incus, backup: Backup, keep: str | None) -> Iterator[tuple[dict, str]]:
    """(volume, the backup that made it) for each copy that backups of this stack left."""
    for found in everything(incus)[1]:
        config = found.get("config") or {}
        maker = config.get(BACKUP_KEY)
        if config.get(STACK_KEY) == backup.stack_id and maker and maker != keep:
            yield found, maker


def _snapshots(incus, backup: Backup, keep: str | None) -> Iterator[tuple[dict, str]]:
    """(volume, snapshot) for each one that a backup made on the volumes of `backup`."""
    for volume in backup.volumes:
        for snapshot in incus.volume_snapshots(_scope(incus, volume), volume["pool"],
                                               volume["source"]):
            if snapshot.startswith(SNAPSHOT_PREFIX) and (
                    keep is None or snapshot != snapshot_name(keep)):
                yield volume, snapshot


def left_something(incus, backup: Backup) -> bool:
    """Whether `clear-leftovers` will find something to remove."""
    return any(True for found in (_copies, _snapshots) for _ in found(incus, backup, backup.id))


def clear(incus, backup: Backup, wait: Callable, keep: str | None = None) -> list[str]:
    """Remove what backups of this stack left in Incus: every copy, and every snapshot of theirs
    on the volumes of `backup`, except those of the backup `keep`."""
    removed = []
    for found, maker in _copies(incus, backup, keep):
        scope = incus.scope(found["project"], target=found.get("location") or None)
        incus.delete_volume(scope, Owner(backup.stack_id, backup.revision, backup=maker),
                            found["pool"], found["name"])
        removed.append(found["name"])
    owner = Owner(backup.stack_id, backup.revision)
    for volume, snapshot in _snapshots(incus, backup, keep):
        wait(incus.delete_volume_snapshot(_scope(incus, volume), owner, volume["pool"],
                                          volume["source"], snapshot))
        removed.append(f"{volume['source']}/{snapshot}")
    return removed


def clear_leftovers(ctx: StepContext) -> StepResult:
    """The room is asked for here again: what was left may have been what took it."""
    backup = _backup(ctx)
    removed = clear(ctx.incus, backup, ctx.wait, keep=backup.id)
    short = room.shortage(ctx.incus, backup.volumes)
    if short is not None:
        return failed(short[1])
    return succeeded(f"removed {', '.join(removed)}" if removed else "nothing was left")


def snapshot_volume(ctx: StepContext) -> StepResult:
    backup, volume = _backup(ctx), _volume(ctx)
    scope, name = _scope(ctx.incus, volume), snapshot_name(backup.id)

    def there() -> bool:
        return name in ctx.incus.volume_snapshots(scope, volume["pool"], volume["source"])
    if there():
        return succeeded(f"{volume['source']}/{name} is already there")
    what = f"snapshot {volume['source']}/{name}"
    result = ctx.wait(ctx.incus.snapshot_volume(
        scope, Owner(backup.stack_id, backup.revision), volume["pool"], volume["source"], name))
    settled = outcome_result(result, what)
    if settled is None:
        settled = succeeded(what) if there() else unknown(f"{what}: its Incus operation vanished")
    return settled


def copy_volume(ctx: StepContext) -> StepResult:
    """Copy the snapshot, then drop it. A copy found here is kept only when the operation that
    made it is known to have succeeded: Incus lists the volume before it is complete.

    The copy's id map is recorded with the backup: the archive's files are owned as that map
    left them, and a restore has to say so to Incus (lab/README.md, "Volume import for a
    restore")."""
    backup, volume = _backup(ctx), _volume(ctx)
    scope, pool, name = _scope(ctx.incus, volume), volume["pool"], snapshot_name(backup.id)
    owner = Owner(backup.stack_id, backup.revision, backup=backup.id)
    what = f"copy {volume['source']} to {volume['copy']}"
    settled = None
    if ctx.previous_operation:
        result = ctx.wait_recorded(ctx.previous_operation)
        if result.outcome is Outcome.SUCCESS:
            settled = succeeded(what)
        elif result.outcome is Outcome.TIMED_OUT:
            return outcome_result(result, what)
    if settled is None:
        if ctx.incus.find_volume(scope, pool, volume["copy"]) is not None:
            ctx.incus.delete_volume(scope, owner, pool, volume["copy"])
        settled = outcome_result(ctx.wait(ctx.incus.copy_volume_snapshot(
            scope, owner, pool, volume["source"], name, volume["copy"])), what)
    if settled is None:
        return unknown(f"{what}: its Incus operation vanished, and a copy says nothing about "
                       f"being complete")
    if settled.status == "succeeded":
        _update(ctx, idmap=ctx.incus.get_volume(scope, pool, volume["copy"]).config.get(IDMAP))
        try:
            ctx.incus.wait(ctx.incus.delete_volume_snapshot(
                scope, Owner(backup.stack_id, backup.revision), pool, volume["source"], name),
                max(1.0, min(60.0, ctx.remaining())))
        except NotFound:
            pass
    return settled


# -- sending them ---------------------------------------------------------------------------------

def _store(ctx: StepContext, name: str, tag: str, write: Callable) -> Stored:
    backup = _backup(ctx)
    tags, new = [backup.id, tag], not usage.repository_expected(backup.stack_id,
                                                                backup.target_id)
    db.session.commit()                     # no transaction stays open for hours
    try:
        with ctx.extras["repository"]() as repository:
            return repository.store(name, tags, write, ctx.remaining(), new=new)
    except NoRepository:
        raise EngineError(usage.GONE) from None


def store_volume(ctx: StepContext) -> StepResult:
    backup, volume = _backup(ctx), _volume(ctx)
    scope = _scope(ctx.incus, volume)
    owner = Owner(backup.stack_id, backup.revision, backup=backup.id)
    copied = None

    def write(sink):
        nonlocal copied
        with closing(ctx.incus.export_volume(scope, owner, volume["pool"],
                                             volume["copy"])) as chunks:
            copied = archive.copy(chunks, sink)
    try:
        stored = _store(ctx, f"{volume['name']}.tar", f"volume={volume['name']}", write)
    except (EngineError, archive.BrokenArchive, IncusUnreachable) as error:
        return failed(f"volume {volume['name']} was not stored: {error}")
    _update(ctx, stored=stored.id, bytes=copied.bytes, sha256=copied.sha256, added=stored.added)
    return succeeded(f"{copied.bytes} bytes read, {stored.added} sent")


def store_description(ctx: StepContext) -> StepResult:
    """Without it the backup does not count, so it goes last."""
    backup = _backup(ctx)
    stack, revision = ctx.extras["described"]()
    data = description.build(backup, stack, revision, ctx.extras["secrets"](),
                             ctx.extras["recovery_key"])
    try:
        stored = _store(ctx, description.DESCRIPTION, "description",
                        lambda sink: sink.write(data))
    except EngineError as error:
        return failed(f"the description was not stored: {error}")
    backup.description = stored.id
    db.session.commit()
    return succeeded("the backup is on the target")


def remove_copies(ctx: StepContext) -> StepResult:
    backup = _backup(ctx)
    owner = Owner(backup.stack_id, backup.revision, backup=backup.id)
    for volume in backup.volumes:
        scope = _scope(ctx.incus, volume)
        if ctx.incus.find_volume(scope, volume["pool"], volume["copy"]) is not None:
            ctx.incus.delete_volume(scope, owner, volume["pool"], volume["copy"])
    return succeeded("the copies are gone")


# -- reading one back -----------------------------------------------------------------------------
# `failed`: what was read is not what was stored. `unknown`: it could not be read, which says
# nothing of the backup.

def read_volume(ctx: StepContext) -> StepResult:
    volume = _volume(ctx)
    db.session.commit()
    read = broken = None
    try:
        with ctx.extras["repository"]() as repository, repository.read(
                volume["stored"], f"{volume['name']}.tar", ctx.remaining()) as stream:
            chunks = iter(lambda: stream.read(_CHUNK), b"")
            try:
                read = archive.copy(chunks)
            except archive.BrokenArchive as error:
                broken = error              # the engine may say why, once all of it is read
                for _ in chunks:
                    pass
    except Damaged as error:
        return failed(f"volume {volume['name']}: {error}")
    except EngineError as error:
        return unknown(f"volume {volume['name']}: {error}")
    if broken is not None:
        return failed(f"volume {volume['name']}: {broken}")
    if (read.bytes, read.sha256) != (volume["bytes"], volume["sha256"]):
        return failed(f"volume {volume['name']}: what was read differs from what was stored")
    return succeeded(f"{read.bytes} bytes read back and equal")


def read_description(ctx: StepContext) -> StepResult:
    backup = _backup(ctx)
    try:
        with ctx.extras["repository"]() as repository:
            description.read(repository, backup, ctx.extras["recovery_key"], ctx.remaining())
    except Damaged as error:
        return failed(f"the description: {error}")
    except EngineError as error:
        return unknown(f"the description: {error}")
    except description.Unusable as error:
        return failed(str(error))
    return succeeded("the description is whole")


_HOURS = 3600
ACTIONS = {action.name: action for action in (
    Action("clear-leftovers", 300, clear_leftovers),
    Action("snapshot-volume", 300, snapshot_volume),
    Action("copy-volume", 4 * _HOURS, copy_volume),         # a dir pool copies every byte
    Action("store-volume", 24 * _HOURS, store_volume),
    Action("store-description", 900, store_description),
    Action("remove-copies", 300, remove_copies),
    Action("read-volume", 24 * _HOURS, read_volume),
    Action("read-description", 900, read_description),
)}
