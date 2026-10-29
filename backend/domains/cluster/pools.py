"""
Growing a loop-backed pool (ADR 0010): from the panel, never shrinking, and only when the
backing filesystem's free space covers it.

A loop file is sparse (a 20 GiB pool used 480 MB on disk, measured 2026-10-12), so the host
filesystem can fill before the pool does. The grow needs new size - pool's use <= backing free.
The backing filesystem's free space comes from a `dir` pool on the same filesystem (PoolBacking).
Without one, it is unknown and the grow is refused.
"""

from domains.cluster.capacity import pool_kind
from domains.cluster.connection import incus_for, registered_cluster
from domains.cluster.models import PoolBacking
from domains.cluster.sizes import format_size, parse_size
from infrastructure.database import db
from infrastructure.incus import IncusError, IncusUnreachable, NotFound, ScopeError
from shared.problem_details import ProblemDetailError


def _member_pool(incus, pool: str, member: str):
    try:
        scope = incus.member_scope(member)
        return scope, incus.pool(scope, pool)
    except ScopeError as error:
        raise ProblemDetailError(404, "Unknown member", str(error)) from None
    except NotFound:
        raise ProblemDetailError(404, "Unknown pool", f"no pool {pool!r} on {member}") from None


def record_backing(pool: str, member: str, dir_pool: str, principal: str) -> PoolBacking:
    cluster = registered_cluster(lock=True)
    with incus_for(cluster) as incus:
        _, target = _member_pool(incus, pool, member)
        if pool_kind(target.data["driver"], target.config) != "loop":
            raise ProblemDetailError(409, "Not a loop-backed pool",
                                     f"{pool} on {member} is not backed by a file.")
        _, backing = _member_pool(incus, dir_pool, member)
        if backing.data["driver"] != "dir":
            raise ProblemDetailError(422, "Not a dir pool", f"{dir_pool} uses "
                                     f"{backing.data['driver']}; its free space is not the "
                                     f"host filesystem's.")
    row = db.session.execute(db.select(PoolBacking).filter_by(pool=pool, member=member)
                             ).scalar_one_or_none()
    if row is None:
        row = PoolBacking(pool=pool, member=member, dir_pool=dir_pool, recorded_by=principal)
        db.session.add(row)
    else:
        row.dir_pool, row.recorded_by = dir_pool, principal
    db.session.commit()
    return row


def grow(pool: str, member: str, new_size: str) -> dict:
    try:
        wanted = parse_size(new_size)
    except ValueError as error:
        raise ProblemDetailError(422, "Invalid size", str(error)) from None
    cluster = registered_cluster(lock=True)
    try:
        with incus_for(cluster) as incus:
            scope, target = _member_pool(incus, pool, member)
            if pool_kind(target.data["driver"], target.config) != "loop":
                raise ProblemDetailError(409, "Not a loop-backed pool",
                                         f"{pool} on {member} has no size corral can change.")
            current = parse_size(target.config["size"])
            if wanted <= current:
                raise ProblemDetailError(422, "A pool never shrinks",
                                         f"{pool} on {member} is {format_size(current)}; Incus "
                                         f"refuses a shrink, so corral does not offer one.")
            backing = db.session.execute(db.select(PoolBacking).filter_by(
                pool=pool, member=member)).scalar_one_or_none()
            if backing is None:
                raise ProblemDetailError(409, "Backing filesystem unknown",
                                         f"Record which dir pool shares the filesystem of "
                                         f"{pool}'s file on {member}. Until then its free space "
                                         f"is unknown (ADR 0010).")
            pool_used = (incus.pool_resources(scope, pool).get("space") or {}).get("used")
            host = incus.pool_resources(scope, backing.dir_pool).get("space") or {}
            if pool_used is None or host.get("total") is None or host.get("used") is None:
                raise ProblemDetailError(409, "Free space unknown",
                                         "The pool's use or the backing filesystem's free space "
                                         "could not be read.")
            needed, free = wanted - pool_used, host["total"] - host["used"]
            if needed > free:
                raise ProblemDetailError(409, "Not enough space on the host",
                                         f"Growing to {format_size(wanted)} can take "
                                         f"{needed} more bytes; the backing filesystem has "
                                         f"{free} free.", needed=needed, free=free)
            incus.set_pool_size(scope, pool, format_size(wanted), target.etag)
            after = incus.pool(scope, pool)
    except (IncusError, IncusUnreachable) as error:
        raise ProblemDetailError(502, "Incus refused or was unreachable", str(error)) from None
    db.session.commit()   # releases the cluster row lock
    return {"pool": pool, "member": member, "size": after.config.get("size"),
            "previous_size": format_size(current)}
