"""Whether there is room for the snapshots and copies of a backup's volumes (ADR 0020, "Taking
one"), and for the temporary copy of a stack ("As built: step 5")."""

from domains.cluster.sizes import parse_size
from domains.stacks import planner

# Their copies share blocks with the volume. Any other driver writes every byte again.
_SHARING_DRIVERS = ("btrfs", "zfs", "ceph")
_ROOM = 1 << 30             # what a sharing copy may need while the volume goes on changing


def shortage(incus, volumes: list[dict]) -> tuple[str, str] | None:
    """(title, detail) of the first pool without room for them, or whose room is unknown."""
    pools: dict[tuple, int] = {}
    for volume in volumes:
        key = (volume["pool"], volume["member"])
        pools[key] = pools.get(key, 0) + parse_size(volume["size"])
    for (pool, member), size in pools.items():
        scope = incus.member_scope(member)
        space = (incus.pool_resources(scope, pool) or {}).get("space") or {}
        if not space.get("total") or space.get("used") is None:
            return ("Free space unknown", f"The free space of pool {pool} on {member} could not "
                                          f"be read, and the copies need room.")
        free = space["total"] - space["used"]
        shares = incus.pool(scope, pool).data["driver"] in _SHARING_DRIVERS
        needed = _ROOM if shares else 2 * size         # the snapshot and the copy
        if free < needed:
            return ("Not enough space", f"Pool {pool} on {member} has {free >> 20} MiB free, and "
                                        f"copying the volumes may need {needed >> 20} MiB.")
    return None


def for_copy(incus, member: str, books: dict[str, int], memory: int) -> list[str]:
    """Why a temporary copy that takes `books` (pool -> bytes) and this much memory does not fit
    on the member beside what runs there."""
    problems = planner.capacity(incus, member, books)
    found = incus.resources(incus.member_scope(member)).get("memory") or {}
    if not found.get("total") or found.get("used") is None:
        return problems + [f"the free memory of {member} is unknown; a copy is never started on "
                           f"an unknown"]
    free = found["total"] - found["used"]
    if memory > free:
        problems.append(f"{member} has {free // 2**20} MiB of memory free; the copy takes "
                        f"{memory // 2**20} MiB")
    return problems
