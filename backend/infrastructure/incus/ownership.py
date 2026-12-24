"""
Ownership keys (ADR 0009): every object corral creates names its stack in `user.corral.*`, and
every destructive call re-reads them first.
"""

from dataclasses import dataclass

from infrastructure.incus.errors import OwnershipError

PREFIX = "user.corral."
STACK_KEY = "user.corral.stack"
REVISION_KEY = "user.corral.revision"
BACKUP_KEY = "user.corral.backup"      # a backup's own copy of a volume (ADR 0020)
# A restore's volumes (ADR 0020, "As built: step 3"). Neither carries `user.corral.volume`, so
# nothing takes one of them for the stack's volume.
RESTORE_KEY = "user.corral.restore"    # imported by that restore and not in place yet
REPLACED_KEY = "user.corral.replaced"  # replaced by that restore and kept
# What an object is for: the stack's volume a restore's one stands for, or, on an object that no
# stack owns, what corral itself made it for (`check_role`).
ROLE_KEY = "user.corral.role"
# On everything of the temporary copy a backup is verified in: the id of the stack it is a copy
# of. Its `user.corral.stack` is the verification's id, which is no stack's (ADR 0009).
COPY_KEY = "user.corral.copy"


@dataclass(frozen=True)
class Owner:
    """The stack an operation is about, and the role of the object inside it."""

    stack: str                 # the stack's uuid
    revision: int
    service: str | None = None
    volume: str | None = None
    slot: str | None = None
    backup: str | None = None
    restore: str | None = None
    replaced: str | None = None
    role: str | None = None
    copy_of: str | None = None

    def keys(self) -> dict:
        keys = {STACK_KEY: self.stack, REVISION_KEY: str(self.revision)}
        if self.service:
            keys["user.corral.service"] = self.service
        if self.volume:
            keys["user.corral.volume"] = self.volume
        if self.slot:
            keys["user.corral.slot"] = self.slot
        if self.backup:
            keys[BACKUP_KEY] = self.backup
        if self.restore:
            keys[RESTORE_KEY] = self.restore
        if self.replaced:
            keys[REPLACED_KEY] = self.replaced
        if self.role:
            keys[ROLE_KEY] = self.role
        if self.copy_of:
            keys[COPY_KEY] = self.copy_of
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


def _roles(keys: dict) -> dict:
    """The `user.corral.*` keys that say what an object is. Its revision says when."""
    return {key: value for key, value in keys.items()
            if key.startswith(PREFIX) and key != REVISION_KEY}


def check_owner(kind: str, name: str, config: dict, owner: "Owner | Unmanaged", *,
                exact: bool = False) -> None:
    """`exact` also refuses an object with any other role than the owner's: a rename or a retag
    acts on the one volume the step expects, never on another of the same stack."""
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
    if config.get(COPY_KEY) != owner.copy_of:
        raise OwnershipError(f"{kind} {name} is "
                             + (f"no part of a copy of stack {owner.copy_of}" if owner.copy_of
                                else f"part of a temporary copy of stack {config[COPY_KEY]}"))
    if owner.backup and config.get(BACKUP_KEY) != owner.backup:
        raise OwnershipError(f"{kind} {name} is not a copy made by backup {owner.backup}")
    if owner.restore and config.get(RESTORE_KEY) != owner.restore:
        raise OwnershipError(f"{kind} {name} was not imported by restore {owner.restore}")
    if owner.replaced and config.get(REPLACED_KEY) != owner.replaced:
        raise OwnershipError(f"{kind} {name} was not kept by restore {owner.replaced}")
    if exact and _roles(config) != _roles(owner.keys()):
        found = ", ".join(f"{k.removeprefix(PREFIX)}={v}" for k, v in sorted(
            _roles(config).items()) if k != STACK_KEY) or "no role"
        raise OwnershipError(f"{kind} {name} is not the one expected: it carries {found}")


def check_role(kind: str, name: str, config: dict, role: str) -> None:
    """For what corral makes for itself and no stack owns, such as the network a copy runs on."""
    if config.get(ROLE_KEY) != role or STACK_KEY in config:
        raise OwnershipError(f"{kind} {name} exists and corral did not make it as its {role} "
                             f"{kind}: it has no {ROLE_KEY}={role}")
