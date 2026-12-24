"""
One volume of a backup, read from the target into a new volume in Incus. A restore
(domains/backups/restore_actions.py) and a verification (domains/backups/verify_actions.py) both
do it, each with an owner of its own.

An imported volume is listed, with its keys, from the start of the unpack, and a failed one until
the end (lab/README.md, "Volume import for a restore"). Only the Incus operation says that it is
whole, so a volume nobody vouches for is deleted and imported again. An import cannot be
cancelled, and its operation names the volume: one that still runs is waited for, also when no
step recorded it.
"""

from collections.abc import Callable
from dataclasses import dataclass

from domains.backups import rewrite
from domains.backups.archive import BrokenArchive, Copied
from domains.backups.port import Damaged, EngineError
from domains.operations.dispatcher import (
    StepContext,
    StepResult,
    outcome_result,
    succeeded,
    unknown,
)
from infrastructure.database import db
from infrastructure.incus import Outcome, Owner

_CHUNK = 1 << 20


class NotImported(Exception):
    """The archive did not reach Incus whole, and Incus was left nothing. `damaged`: the target
    answered, and what it keeps is not what was stored."""

    def __init__(self, message: str, damaged: bool):
        super().__init__(message)
        self.damaged = damaged


@dataclass(frozen=True)
class Arrival:
    """A backup's volume (`source`) and the volume it becomes (`name`)."""
    source: str
    name: str
    pool: str
    size: str
    stored: str
    bytes: int
    sha256: str
    idmap: str | None

    @classmethod
    def of(cls, volume: dict, source: str, name: str) -> "Arrival":
        return cls(source, name, volume["pool"], volume["size"], volume["stored"],
                   volume["bytes"], volume["sha256"], volume["idmap"])


def archive(repository, volume: Arrival, timeout: float):
    """What the client sends as the import's body, once it says which keys the volume gets.

    Incus takes the end of the request for the end of the archive, so the last piece (the
    archive's end, which `rewrite.stream` gives only for the bytes that were stored) is sent
    only after the backup's tool has ended well too. Anything else raises here, and the request
    is never finished."""
    def body(keys: dict):
        def change(text: bytes) -> bytes:
            return rewrite.index(text, name=volume.name, keys=keys, size=volume.size,
                                 idmap=volume.idmap)
        held, broken = None, None
        with repository.read(volume.stored, f"{volume.source}.tar", timeout) as stream:
            try:
                for piece in rewrite.stream(iter(lambda: stream.read(_CHUNK), b""), change,
                                            Copied(volume.bytes, volume.sha256)):
                    if held is not None:
                        yield held
                    held = piece
            except BrokenArchive as error:
                if stream.read(1):
                    raise           # more was coming: it is the archive that is wrong
                broken = error      # nothing more came, and the tool may say why as it ends
        if broken is not None:
            raise broken
        if held is not None:
            yield held
    return body


def bring(ctx: StepContext, scope, owner: Owner, volume: Arrival,
          mark: Callable[[], None]) -> StepResult:
    """Import it, or settle an import that was asked for before. `mark` records that it is
    whole. Raises NotImported."""
    name, pool = volume.name, volume.pool
    what = f"{volume.source} imported as {name}"

    def there() -> bool:
        return ctx.incus.find_volume(scope, pool, name) is not None

    def asked_before(result) -> StepResult | None:
        """How an import that was already asked for ended, or None when nothing vouches for
        what it left."""
        if result.outcome is Outcome.SUCCESS and there():
            # Read after its end: a delete sent meanwhile waits for the import and is then
            # made, so an import can end well and leave no volume (lab, 2026-12-23).
            mark()
            return succeeded(what)
        if result.outcome is Outcome.TIMED_OUT:
            return outcome_result(result, what)
        return None

    # An import an earlier run, or an earlier plan's step, asked for: Incus says how it ended.
    recorded = ctx.previous_operation or ctx.step.params.get("waits")
    settled = asked_before(ctx.wait_recorded(recorded)) if recorded else None
    left = settled is None and there()
    if left:
        # Incus may have accepted an import that no step got to record. It cannot be cancelled,
        # and deleting the volume under it is nobody's to try.
        running = ctx.incus.find_volume_import(scope, pool, name)
        if running is not None:
            settled = asked_before(ctx.wait(running))
            left = there()                  # a failed import takes its volume along
    if settled is not None:
        return settled
    if left:
        ctx.incus.delete_volume(scope, owner, pool, name)   # nobody vouches for it
    db.session.commit()                     # no transaction stays open for hours

    try:
        with ctx.extras["repository"]() as repository:
            operation = ctx.incus.import_volume(scope, owner, pool, name,
                                                archive(repository, volume, ctx.remaining()))
    except (EngineError, BrokenArchive) as error:
        damaged = isinstance(error, (Damaged, BrokenArchive)) \
            and not isinstance(error, rewrite.NotRewritable)
        raise NotImported(f"volume {volume.source} was not imported, and Incus was left nothing: "
                          f"{error}", damaged) from None
    settled = outcome_result(ctx.wait(operation), what)
    if settled is None:
        return unknown(f"{what}: its Incus operation vanished, and a volume says nothing about "
                       f"being complete")
    if settled.status == "succeeded":
        mark()
    return settled
