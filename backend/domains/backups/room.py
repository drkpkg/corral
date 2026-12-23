"""Whether the pools have room for the snapshots and copies of a backup's volumes (ADR 0020,
"Taking one")."""

from domains.cluster.sizes import parse_size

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
