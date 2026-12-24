import uuid
from datetime import UTC, datetime

from sqlalchemy import Index, UniqueConstraint, text

from infrastructure.database import db


def _now():
    return datetime.now(UTC)


def _uuid():
    return str(uuid.uuid4())


STACK_STATUSES = ("new", "applying", "active", "failed", "unknown", "deleting", "deleted",
                  "restoring")


class Stack(db.Model):
    """A stack and where it lives. Its id is the `user.corral.stack` key on everything it owns
    in Incus (ADR 0009). The name is free again only once the stack is `deleted`, which a delete
    reaches only when nothing it named is left (ADR 0005, rule 8)."""

    __tablename__ = "stack"
    __table_args__ = (
        Index("stack_name_live", "name", unique=True,
              postgresql_where=text("status <> 'deleted'")),
    )

    id = db.Column(db.String(36), primary_key=True, default=_uuid)
    name = db.Column(db.String(30), nullable=False)
    project = db.Column(db.String(63), nullable=False)
    member = db.Column(db.String(63))               # recorded by the first apply (ADR 0008)
    role = db.Column(db.String(16))                 # None, or "ingress" for a member's Caddy
    status = db.Column(db.String(16), nullable=False, default="new")
    latest_revision = db.Column(db.Integer, nullable=False, default=0)
    applied_revision = db.Column(db.Integer)        # None until an apply completes
    created_by = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    deleted_at = db.Column(db.DateTime(timezone=True))


class StackRevision(db.Model):
    """One accepted edit, immutable: the YAML exactly as written and its normalized form
    (ADR 0004). Secret values are never part of it."""

    __tablename__ = "stack_revision"
    __table_args__ = (UniqueConstraint("stack_id", "number", name="stack_revision_number"),)

    id = db.Column(db.Integer, primary_key=True)
    stack_id = db.Column(db.String(36), db.ForeignKey("stack.id"), nullable=False)
    number = db.Column(db.Integer, nullable=False)
    manifest = db.Column(db.Text, nullable=False)
    normalized = db.Column(db.JSON, nullable=False)
    digest = db.Column(db.String(64), nullable=False)
    message = db.Column(db.String(500))
    author = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)


class StackSecret(db.Model):
    """A secret's value, encrypted (shared/encryption.py). A generated one is made once, when the
    revision that declares it is stored, and never rotated by an apply. A provided one has no
    value until someone sets it, and a plan that needs it is refused until then."""

    __tablename__ = "stack_secret"
    __table_args__ = (UniqueConstraint("stack_id", "name", name="stack_secret_name"),)

    id = db.Column(db.Integer, primary_key=True)
    stack_id = db.Column(db.String(36), db.ForeignKey("stack.id"), nullable=False)
    name = db.Column(db.String(20), nullable=False)
    source = db.Column(db.String(16), nullable=False)       # generate | provided
    value_encrypted = db.Column(db.Text)
    # The values it had before, as a JSON list, encrypted. An instance keeps the ones it was
    # created with, so an error has to hide them too. Nothing else reads them.
    replaced_encrypted = db.Column(db.Text)
    set_by = db.Column(db.String(255))
    set_at = db.Column(db.DateTime(timezone=True))


PLAN_STATUSES = ("ready", "applied", "stale")


class Plan(db.Model):
    """What an apply would do, stored with the hash of everything it was computed from
    (ADR 0005). Apply recomputes it and refuses when the hash differs."""

    __tablename__ = "plan"

    id = db.Column(db.String(36), primary_key=True, default=_uuid)
    stack_id = db.Column(db.String(36), db.ForeignKey("stack.id"), nullable=False)
    kind = db.Column(db.String(16), nullable=False)           # operations/runner.py APPLIERS
    revision = db.Column(db.Integer)                          # the revision an apply plan is for
    member = db.Column(db.String(63), nullable=False)
    document = db.Column(db.JSON, nullable=False)             # actions, summary, notes; no secret
    hash = db.Column(db.String(64), nullable=False)
    status = db.Column(db.String(16), nullable=False, default="ready")
    created_by = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)


class StackDeletion(db.Model):
    """One applied delete plan (ADR 0020, "Delete"): the operations that take and read a last
    backup, then the one that destroys the stack. Its id is the plan's."""

    __tablename__ = "stack_deletion"

    id = db.Column(db.String(36), db.ForeignKey("plan.id"), primary_key=True)
    stack_id = db.Column(db.String(36), db.ForeignKey("stack.id"), nullable=False, index=True)
    # The last backup, taken for this deletion or reused by it.
    backup_id = db.Column(db.String(36), db.ForeignKey("backup.id", ondelete="SET NULL"),
                          index=True)
    asked = db.Column(db.String(16), nullable=False)            # none, or the backup's level
    # running | completed | failed | unknown
    status = db.Column(db.String(16), nullable=False, default="running")
    status_before = db.Column(db.String(16), nullable=False)    # the stack's, when it was applied
    # From here on something of the stack may be gone.
    destroying = db.Column(db.Boolean, nullable=False, default=False)
    error = db.Column(db.Text)                                  # redacted
    created_by = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    finished_at = db.Column(db.DateTime(timezone=True))
