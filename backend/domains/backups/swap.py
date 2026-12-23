"""
Which volume is which while a restore runs, and what is left of putting one in place (ADR 0020,
"As built: step 3").

A stack's volumes are told apart by their keys, never by their names:

    current    user.corral.volume=<v>                              <stack>-<v>
    incoming   user.corral.restore=<R>, user.corral.role=<v>       corral-restore-<R[:8]>-<i>
    kept       user.corral.replaced=<R>, user.corral.role=<v>      corral-replaced-<R[:8]>-<i>

N is the derived name, I the incoming one and K the kept one. The swap renames N to K and I to N,
then marks K as kept and N as current. A cut can leave it after any of the four, so each step
reads the three names and does only what is missing:

    N          I          K          left to do
    current    incoming   -          rename N to K, rename I to N, mark K, mark N
    -          incoming   current    rename I to N, mark K, mark N
    incoming   -          current    mark K, mark N
    incoming   -          kept       mark N
    current    -          kept       nothing

A volume the target did not have (`create`) has no K: rename I to N, then mark N.

Marking N is the swap's last write, made only after the devices name N and the secrets are set.
Until then N carries the restore's keys and no volume carries `user.corral.volume=<v>`, so an
apply plan refuses the stack: it would start the services on the wrong volume, or with the wrong
secrets.
"""

from infrastructure.incus import Owner
from infrastructure.incus.ownership import PREFIX, REVISION_KEY

REPLACE, CREATE = "replace", "create"
CURRENT, INCOMING, KEPT, OTHER = "current", "incoming", "kept", "another"
KEEP, PLACE, MARK_KEPT, MARK_PLACED = "keep", "place", "mark-kept", "mark-placed"


class Incoherent(Exception):
    """The three names hold something no step of this restore left."""


def incoming_name(restore: str, index: int) -> str:
    return f"corral-restore-{restore[:8]}-{index}"


def kept_name(restore: str, index: int) -> str:
    return f"corral-replaced-{restore[:8]}-{index}"


def current(stack: str, revision: int, role: str) -> Owner:
    return Owner(stack, revision, volume=role)


def incoming(stack: str, revision: int, restore: str, role: str) -> Owner:
    return Owner(stack, revision, restore=restore, role=role)


def kept(stack: str, revision: int, restore: str, role: str) -> Owner:
    return Owner(stack, revision, replaced=restore, role=role)


def _roles(keys: dict) -> dict:
    return {key: value for key, value in keys.items()
            if key.startswith(PREFIX) and key != REVISION_KEY}


def part(config: dict | None, stack: str, restore: str, role: str) -> str | None:
    """What a volume with this config is to restore `restore` of `role`. None: no volume."""
    if config is None:
        return None
    held = _roles(config)
    for name, owner in ((CURRENT, current(stack, 0, role)),
                        (INCOMING, incoming(stack, 0, restore, role)),
                        (KEPT, kept(stack, 0, restore, role))):
        if held == _roles(owner.keys()):
            return name
    return OTHER


def _found(n, i, k) -> str:
    return ", ".join(f"{name} is {what or 'not there'}"
                     for name, what in (("the stack's name", n), ("the restored volume", i),
                                        ("the kept name", k)))


def left(mode: str, n: str | None, i: str | None, k: str | None) -> list[str]:
    """The moves still to make, given what N, I and K are now (`part`). Raises Incoherent for
    anything that is not a row of the table above."""
    refused = Incoherent(f"found what no step of this restore leaves: {_found(n, i, k)}")
    if mode == REPLACE and k is None:
        # Nothing is moved aside unless its replacement is there.
        if (n, i) != (CURRENT, INCOMING):
            raise refused
        return [KEEP, PLACE, MARK_KEPT, MARK_PLACED]
    # Nothing is put in place unless what it replaces was kept.
    if (mode == REPLACE and k not in (CURRENT, KEPT)) or (mode == CREATE and k is not None):
        raise refused
    moves = []
    if (n, i) == (None, INCOMING):
        moves.append(PLACE)
        n, i = INCOMING, None
    if i is not None or n not in (CURRENT, INCOMING) or (n, k) == (CURRENT, CURRENT) \
            or (n, k) == (INCOMING, KEPT) and PLACE in moves:
        raise refused
    if k == CURRENT:
        moves.append(MARK_KEPT)
    if n == INCOMING:
        moves.append(MARK_PLACED)
    return moves
