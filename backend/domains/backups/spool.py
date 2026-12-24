"""
Where Incus spools the archive of an import, and whether it has the room (ADR 0020, "Restore").

Incus writes an import's whole body to the target member's backups directory before it answers,
and keeps it until it has extracted it (lab/README.md, "Volume import for a restore"). That
directory is the member's own disk unless `storage.backups_volume` names a volume, and Incus
gives the free space of a volume only. So the largest archive is booked there when the room can
be read, and otherwise the import goes on only when it was asked to.
"""

from infrastructure.incus import IncusError, ScopeError

SPOOL_KEY = "storage.backups_volume"        # a member's own server key: "<pool>/<volume>"
_SPOOL_PROJECT = "default"                  # where Incus keeps a member's own volumes
ACCEPT_SPOOL = "accept_unknown_spool"       # the request's field that goes on without the room


def amount(size: int) -> str:
    for unit, scale in (("GiB", 2**30), ("MiB", 2**20), ("KiB", 2**10)):
        if size >= scale:
            return f"{size / scale:.1f} {unit}"
    return f"{size} B"


def _spool_free(incus, member: str, volume: str) -> int | None:
    """What is left of the quota of the member's backups volume, or None when Incus does not
    say: no quota, a driver that does not measure use, or a volume it does not find."""
    pool, _, name = volume.partition("/")
    try:
        usage = incus.volume_state(incus.scope(_SPOOL_PROJECT, target=member), pool, "custom",
                                   name).get("usage") or {}
    except (IncusError, ScopeError):
        return None
    total, used = usage.get("total"), usage.get("used")
    return total - used if total and used is not None else None


def spool(incus, member: str, needed: int, accept: bool) -> tuple[dict, list[str], list[str]]:
    """(the plan's `spool` section, problems, notes) for an import whose largest archive is
    `needed` bytes. Room that is known and too small refuses the plan whatever was asked; room
    that is unknown refuses it unless the request accepted that."""
    volume = incus.server_config(incus.member_scope(member)).get(SPOOL_KEY) or None
    free = _spool_free(incus, member, volume) if volume and needed else None
    section = {"member": member, "volume": volume, "needed": needed, "free": free,
               "accepted": False}
    if not needed:
        return section, [], []
    written = (f"Incus on {member} writes each archive whole to its backups directory before "
               f"it extracts it (up to {amount(needed)} here)")
    if free is not None:
        if needed <= free:
            return section, [], []
        return section, [f"{written}, and the volume it keeps them on, {volume}, has "
                         f"{amount(free)} free"], []
    unknown = (f"the room left on its volume {volume} could not be read" if volume else
               f"that is the member's own disk, whose free space Incus does not give "
               f"(no {SPOOL_KEY} is set)")
    if not accept:
        return section, [f"{written}, and {unknown}. A plan is never built on an unknown: ask "
                         f"again with {ACCEPT_SPOOL} to go on without it"], []
    section["accepted"] = True
    return section, [], [f"{written}, and {unknown}. This plan goes on without knowing it: an "
                         f"import that finds no room fails before any service is stopped, and "
                         f"a full disk may trouble the member itself."]
