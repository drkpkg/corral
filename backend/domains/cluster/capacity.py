"""
Booked against real capacity, per pool and member (ADR 0008, ADR 0012).

What each Incus driver reports was measured on 2026-10-12 (lab/README.md):
* a volume's state has `total` (its quota, 0 when none) and `used` only where the driver can
  measure it (btrfs with a quota). `dir` reports no `used`;
* image volumes have no state endpoint, and `dir` pools create none.

A volume books its quota, or else its measured use, or else it is unknown. Image volumes book
nothing; their space shows in the pool's real use, so free = total - max(booked, used). One unknown
volume makes the pool's booked and free capacity unknown (unknown is not zero), and the volume is
named as the reason.
"""

from domains.cluster.sizes import parse_size

LOOP_PREFIX = "/var/lib/incus/disks/"


def pool_kind(driver: str, config: dict) -> str:
    source = config.get("source") or ""
    if driver == "dir":
        return "dir"
    if source.startswith(LOOP_PREFIX) and source.endswith(".img") and config.get("size"):
        return "loop"
    if config.get("volatile.initial_source", "").startswith("/dev/") or source.startswith("/dev/"):
        return "disk"
    return "other"


def volume_booking(volume: dict, state: dict | None, error: str | None) -> tuple[int | None, str]:
    """(bytes booked or None, how it was counted)."""
    if error is not None:
        return None, f"state not readable: {error}"
    usage = (state or {}).get("usage") or state or {}
    quota = usage.get("total") or 0
    if quota > 0:
        return quota, "quota"
    if "used" in usage and usage["used"] is not None:
        return usage["used"], "measured use (no quota)"
    return None, "no quota, and the driver reports no use"


def pool_capacity(*, pool: str, member: str, driver: str, config: dict, resources: dict | None,
                  volumes: list[dict], managed: set) -> dict:
    """`volumes`: this pool's volumes on this member, each with `project`, `type`, `name`,
    `config` and the result of reading its state (`state` or `state_error`). `managed`: the
    (project, type, name) of volumes whose instance or volume carries `user.corral.stack`."""
    kind = pool_kind(driver, config)
    booked, unknown, by_owner = 0, [], {"managed": 0, "unmanaged": 0}
    for volume in volumes:
        if volume.get("type") == "image":
            continue
        amount, how = volume_booking(volume, volume.get("state"), volume.get("state_error"))
        key = (volume.get("project"), volume.get("type"), volume.get("name"))
        if amount is None:
            unknown.append({"project": key[0], "type": key[1], "name": key[2], "reason": how})
            continue
        booked += amount
        by_owner["managed" if key in managed else "unmanaged"] += amount
    total = (resources or {}).get("total")
    used = (resources or {}).get("used")
    booked_value = None if unknown else booked
    free = None
    if booked_value is not None and total is not None and used is not None:
        free = total - max(booked_value, used)
    return {
        "pool": pool, "member": member, "driver": driver, "kind": kind,
        "size": parse_size(config["size"]) if kind == "loop" else None,
        "total": total, "used": used,
        "booked": booked_value, "booked_managed": by_owner["managed"] if not unknown else None,
        "booked_unmanaged": by_owner["unmanaged"] if not unknown else None,
        "free": free, "unknown_volumes": unknown,
        "quota_enforced": kind != "dir",
        "growable": kind == "loop",
    }
