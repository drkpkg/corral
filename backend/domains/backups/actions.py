"""
The steps of taking a backup and of reading one back (ADR 0020, "Taking one"). They converge like
a stack's (domains/stacks/actions.py): run again, a step redoes only what is not certain.

A copy is a volume with `user.corral.stack` and `user.corral.backup`: it belongs to the stack, so
deleting the stack removes it, and a plan never takes it for the stack's own volume.
"""

import json
from collections.abc import Callable
from contextlib import closing

from cryptography.fernet import Fernet

from domains.backups import archive
from domains.backups.models import Backup
from domains.backups.port import EngineError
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
DESCRIPTION = "description.json"
_CHUNK = 1 << 20


def snapshot_name(backup_id: str) -> str:
    return SNAPSHOT_PREFIX + backup_id[:8]


def secrets_box(recovery_key: str) -> Fernet:
    """The recovery key is 32 bytes in base64url without its padding, which Fernet asks for."""
    return Fernet(recovery_key + "=")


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

def clear(incus, backup: Backup, wait: Callable, keep: str | None = None) -> list[str]:
    """Remove what backups of this stack left in Incus: every copy, and every snapshot of theirs
    on the volumes of `backup`, except those of the backup `keep`."""
    removed = []
    for found in everything(incus)[1]:
        config = found.get("config") or {}
        maker = config.get(BACKUP_KEY)
        if config.get(STACK_KEY) != backup.stack_id or not maker or maker == keep:
            continue
        scope = incus.scope(found["project"], target=found.get("location") or None)
        incus.delete_volume(scope, Owner(backup.stack_id, backup.revision, backup=maker),
                            found["pool"], found["name"])
        removed.append(found["name"])
    owner = Owner(backup.stack_id, backup.revision)
    for volume in backup.volumes:
        scope = _scope(incus, volume)
        for snapshot in incus.volume_snapshots(scope, volume["pool"], volume["source"]):
            if snapshot.startswith(SNAPSHOT_PREFIX) and (
                    keep is None or snapshot != snapshot_name(keep)):
                wait(incus.delete_volume_snapshot(scope, owner, volume["pool"],
                                                  volume["source"], snapshot))
                removed.append(f"{volume['source']}/{snapshot}")
    return removed


def clear_leftovers(ctx: StepContext) -> StepResult:
    backup = _backup(ctx)
    removed = clear(ctx.incus, backup, ctx.wait, keep=backup.id)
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
    made it is known to have succeeded: Incus lists the volume before it is complete."""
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
        try:
            ctx.incus.wait(ctx.incus.delete_volume_snapshot(
                scope, Owner(backup.stack_id, backup.revision), pool, volume["source"], name),
                max(1.0, min(60.0, ctx.remaining())))
        except NotFound:
            pass
    return settled


# -- sending them ---------------------------------------------------------------------------------

def store_volume(ctx: StepContext) -> StepResult:
    backup, volume = _backup(ctx), _volume(ctx)
    scope = _scope(ctx.incus, volume)
    owner = Owner(backup.stack_id, backup.revision, backup=backup.id)
    name, tags = f"{volume['name']}.tar", [backup.id, f"volume={volume['name']}"]
    copied = None
    db.session.commit()                     # no transaction stays open for hours

    def write(sink):
        nonlocal copied
        with closing(ctx.incus.export_volume(scope, owner, volume["pool"],
                                             volume["copy"])) as chunks:
            copied = archive.copy(chunks, sink)
    try:
        with ctx.extras["repository"]() as repository:
            stored = repository.store(name, tags, write, ctx.remaining())
    except (EngineError, archive.BrokenArchive, IncusUnreachable) as error:
        return failed(f"volume {volume['name']} was not stored: {error}")
    _update(ctx, stored=stored.id, bytes=copied.bytes, sha256=copied.sha256, added=stored.added)
    return succeeded(f"{copied.bytes} bytes read, {stored.added} sent")


def store_description(ctx: StepContext) -> StepResult:
    """Without it the backup does not count, so it goes last."""
    backup = _backup(ctx)
    stack, revision = ctx.extras["described"]()
    secrets = json.dumps(ctx.extras["secrets"]()).encode()
    described = {
        "format": 1, "backup": backup.id, "created_at": backup.created_at.isoformat(),
        "stack": {"id": stack.id, "name": stack.name, "project": stack.project},
        "revision": revision.number, "manifest": revision.manifest,
        "secrets": secrets_box(ctx.extras["recovery_key"]).encrypt(secrets).decode(),
        "volumes": [{key: v[key] for key in ("name", "size", "stored", "bytes", "sha256")}
                    for v in backup.volumes],
    }
    data = json.dumps(described, indent=1).encode()
    try:
        with ctx.extras["repository"]() as repository:
            stored = repository.store(DESCRIPTION, [backup.id, "description"],
                                      lambda sink: sink.write(data), ctx.remaining())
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

def read_volume(ctx: StepContext) -> StepResult:
    volume = _volume(ctx)
    db.session.commit()
    try:
        with ctx.extras["repository"]() as repository, repository.read(
                volume["stored"], f"{volume['name']}.tar", ctx.remaining()) as stream:
            read = archive.copy(iter(lambda: stream.read(_CHUNK), b""))
    except (EngineError, archive.BrokenArchive) as error:
        return failed(f"volume {volume['name']}: {error}")
    if (read.bytes, read.sha256) != (volume["bytes"], volume["sha256"]):
        return failed(f"volume {volume['name']}: what was read differs from what was stored")
    return succeeded(f"{read.bytes} bytes read back and equal")


def read_description(ctx: StepContext) -> StepResult:
    backup = _backup(ctx)
    try:
        with ctx.extras["repository"]() as repository, repository.read(
                backup.description, DESCRIPTION, ctx.remaining()) as stream:
            described = json.loads(stream.read())
        secrets_box(ctx.extras["recovery_key"]).decrypt(described["secrets"])
        same = described["backup"] == backup.id and [
            (v["name"], v["stored"], v["sha256"]) for v in described["volumes"]] == [
            (v["name"], v["stored"], v["sha256"]) for v in backup.volumes]
    except EngineError as error:
        return failed(f"the description: {error}")
    except Exception as error:      # noqa: BLE001 - whatever is wrong with it, it is not usable
        return failed(f"the description is not usable ({type(error).__name__})")
    return succeeded("the description is whole") if same else failed(
        "the description is of another backup")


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
