from datetime import UTC, datetime

from sqlalchemy import CheckConstraint, UniqueConstraint

from infrastructure.database import db


def _now():
    return datetime.now(UTC)


class Cluster(db.Model):
    """The one cluster corral manages (ADR 0001). The `singleton` column makes a second row
    impossible rather than merely unexpected."""

    __tablename__ = "cluster"
    __table_args__ = (CheckConstraint("singleton", name="cluster_is_singleton"),)

    id = db.Column(db.Integer, primary_key=True)
    singleton = db.Column(db.Boolean, nullable=False, default=True, unique=True)
    name = db.Column(db.String(63), nullable=False)
    addresses = db.Column(db.JSON, nullable=False)          # member URLs, tried in order
    server_cert = db.Column(db.Text, nullable=False)        # pinned PEM (ADR 0002)
    client_cert = db.Column(db.Text, nullable=False)
    client_key_encrypted = db.Column(db.Text, nullable=False)   # shared/encryption.py
    domain = db.Column(db.String(253))                      # cluster.domain (ADR 0013)
    stack_pool = db.Column(db.String(63))       # where stacks' root disks and volumes go
    stack_network = db.Column(db.String(63))    # the bridge stacks' instances join (ADR 0008)
    ingress_tls = db.Column(db.String(16))      # stated, never inferred (ADR 0007): internal
    ingress_http_port = db.Column(db.Integer, nullable=False, default=9080)    # ADR 0007
    ingress_https_port = db.Column(db.Integer, nullable=False, default=9443)
    registered_by = db.Column(db.String(255), nullable=False)
    registered_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)


class PoolBacking(db.Model):
    """Which `dir` pool shares the filesystem that holds a loop-backed pool's file, on one
    member. Nothing in the Incus API says so; setup measures it (st_dev) or an admin states it.
    Without a row, the backing filesystem's free space is unknown and a grow is refused
    (ADR 0010)."""

    __tablename__ = "pool_backing"
    __table_args__ = (UniqueConstraint("pool", "member", name="pool_backing_pool_member"),)

    id = db.Column(db.Integer, primary_key=True)
    pool = db.Column(db.String(63), nullable=False)
    member = db.Column(db.String(63), nullable=False)
    dir_pool = db.Column(db.String(63), nullable=False)
    recorded_by = db.Column(db.String(255), nullable=False)
    recorded_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)


class MemberAction(db.Model):
    """One change to a cluster member from the panel: its fields, or an evacuate or a restore.
    Who, which member, what, and how it ended, like an instance action (ADR 0015)."""

    __tablename__ = "member_action"

    id = db.Column(db.Integer, primary_key=True)
    principal = db.Column(db.String(255), nullable=False)
    member = db.Column(db.String(63), nullable=False, index=True)
    action = db.Column(db.String(32), nullable=False)     # edit | evacuate | restore
    detail = db.Column(db.String(500))
    outcome = db.Column(db.String(16), nullable=False)    # succeeded | failed | unknown | refused
    message = db.Column(db.Text)
    at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
