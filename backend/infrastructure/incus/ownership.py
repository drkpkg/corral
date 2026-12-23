"""
Ownership keys (ADR 0009): every object corral creates names its stack in `user.corral.*`, and
every destructive call re-reads them first.
"""

from dataclasses import dataclass

from infrastructure.incus.errors import OwnershipError

PREFIX = "user.corral."
STACK_KEY = "user.corral.stack"
BACKUP_KEY = "user.corral.backup"      # a backup's own copy of a volume (ADR 0020)


@dataclass(frozen=True)
class Owner:
    """The stack an operation is about, and the role of the object inside it."""

    stack: str                 # the stack's uuid
    revision: int
    service: str | None = None
    volume: str | None = None
    slot: str | None = None
    backup: str | None = None

    def keys(self) -> dict:
        keys = {STACK_KEY: self.stack, "user.corral.revision": str(self.revision)}
        if self.service:
            keys["user.corral.service"] = self.service
        if self.volume:
            keys["user.corral.volume"] = self.volume
        if self.slot:
            keys["user.corral.slot"] = self.slot
        if self.backup:
            keys[BACKUP_KEY] = self.backup
        return keys


class Unmanaged:
    """The target of a direct action on an instance no stack owns (ADR 0015). The guard then
    refuses any instance that carries `user.corral.stack`: a stack's instance is never reached
    through the unmanaged path. An instance created with it carries no corral key (ADR 0017)."""

    stack = None

    def __repr__(self):
        return "UNMANAGED"


UNMANAGED = Unmanaged()


def refuse_caller_keys(config: dict) -> None:
    """Only the client writes `user.corral.*`. A spec that carries them is refused."""
    smuggled = sorted(key for key in config if key.startswith(PREFIX))
    if smuggled:
        raise OwnershipError(f"user.corral.* keys are written by the client, not passed in: "
                             f"{', '.join(smuggled)}")


def check_owner(kind: str, name: str, config: dict, owner: "Owner | Unmanaged") -> None:
    holder = config.get(STACK_KEY)
    if owner is UNMANAGED:
        if holder is not None:
            raise OwnershipError(f"{kind} {name} belongs to stack {holder}: act through the "
                                 f"stack, not on the instance")
        return
    if holder is None:
        raise OwnershipError(f"{kind} {name} has no {STACK_KEY}: it is not corral's (unmanaged)")
    if holder != owner.stack:
        raise OwnershipError(f"{kind} {name} belongs to stack {holder}, not {owner.stack}")
    if owner.backup and config.get(BACKUP_KEY) != owner.backup:
        raise OwnershipError(f"{kind} {name} is not a copy made by backup {owner.backup}")
