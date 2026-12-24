import uuid
from datetime import UTC, datetime

from sqlalchemy import CheckConstraint, Index, UniqueConstraint, text

from infrastructure.database import db


def _now():
    return datetime.now(UTC)


# What is known of a complete backup, from the least (ADR 0020, "Verification"): it is on the
# target; all of it was read back and is what was stored; its stack started from it.
LEVELS = ("stored", "readable", "verified")


def at_least(status: str, level: str) -> bool:
    return status in LEVELS and LEVELS.index(status) >= LEVELS.index(level)


class Target(db.Model):
    """A place backups go (ADR 0020). Its kind, prefix and encryption never change: the backups
    already there depend on them."""

    __tablename__ = "backup_target"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(30), nullable=False, unique=True)
    kind = db.Column(db.String(16), nullable=False)             # infrastructure/targets KINDS
    prefix = db.Column(db.String(200), nullable=False)
    encrypted = db.Column(db.Boolean, nullable=False, default=True)
    settings_encrypted = db.Column(db.Text, nullable=False)     # JSON, credentials included
    checked_at = db.Column(db.DateTime(timezone=True))
    check_error = db.Column(db.Text)                            # None when the check passed
    created_by = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)


class RecoveryKey(db.Model):
    """The key that reads the backups without corral's database (ADR 0020). There is one, made
    with the first target, and it is never replaced: old backups need it."""

    __tablename__ = "backup_recovery_key"
    __table_args__ = (CheckConstraint("singleton", name="backup_recovery_key_is_singleton"),)

    id = db.Column(db.Integer, primary_key=True)
    singleton = db.Column(db.Boolean, nullable=False, default=True, unique=True)
    key_encrypted = db.Column(db.Text, nullable=False)          # shared/encryption.py
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    downloaded_at = db.Column(db.DateTime(timezone=True))
    downloaded_by = db.Column(db.String(255))


class Backup(db.Model):
    """One backup of a stack on a target. It exists on the target once its description does."""

    __tablename__ = "backup"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    stack_id = db.Column(db.String(36), db.ForeignKey("stack.id"), nullable=False, index=True)
    target_id = db.Column(db.Integer, db.ForeignKey("backup_target.id"), nullable=False,
                          index=True)
    revision = db.Column(db.Integer, nullable=False)
    # running | stored | readable | verified (LEVELS) | failed | unknown | deleting. The last one
    # stays until its snapshots are forgotten, and is not restored from.
    status = db.Column(db.String(16), nullable=False, default="running")
    # One object per volume: name, project, member, pool, source, copy and size from the start;
    # stored, bytes, sha256 and added once it is on the target.
    volumes = db.Column(db.JSON, nullable=False)
    description = db.Column(db.String(64))                      # its id in the repository
    error = db.Column(db.Text)
    readable_at = db.Column(db.DateTime(timezone=True))
    check_error = db.Column(db.Text)                            # None when the last check passed
    verified_at = db.Column(db.DateTime(timezone=True))
    # Why it is not known to be `verified`, when that was asked for. None once it is.
    verify_error = db.Column(db.Text)
    created_by = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    finished_at = db.Column(db.DateTime(timezone=True))
    scheduled_for = db.Column(db.DateTime(timezone=True))       # None: taken by hand

    @property
    def completed(self) -> bool:
        """All of it is on the target, and it is there to be kept."""
        return self.description is not None and self.status != "deleting"


class ScheduledRun(db.Model):
    """One due time of a stack's backup, check or prune (ADR 0020, "Schedule and retention"). A
    due time has one row, so it runs once. Each stack and kind has one `waiting` row, for its
    next due time or for one that has come and could not start yet."""

    __tablename__ = "backup_run"
    __table_args__ = (
        UniqueConstraint("stack_id", "kind", "due_at", name="backup_run_due_once"),
        Index("backup_run_one_waiting", "stack_id", "kind", unique=True,
              postgresql_where=text("status = 'waiting'")),
    )

    id = db.Column(db.Integer, primary_key=True)
    stack_id = db.Column(db.String(36), db.ForeignKey("stack.id"), nullable=False)
    kind = db.Column(db.String(8), nullable=False)              # backup | check | prune
    due_at = db.Column(db.DateTime(timezone=True), nullable=False)
    # waiting → running → completed | failed. `missed`: it could not start before the next one.
    status = db.Column(db.String(16), nullable=False, default="waiting")
    reason = db.Column(db.Text)                 # why it waits, was missed or failed
    refused = db.Column(db.Boolean, nullable=False, default=False)  # not just another's turn
    tried_at = db.Column(db.DateTime(timezone=True))
    # What it runs. While it waits for another operation, that one.
    operation_id = db.Column(db.Integer, db.ForeignKey("operation.id"), index=True)
    started_at = db.Column(db.DateTime(timezone=True))
    finished_at = db.Column(db.DateTime(timezone=True))


class Restore(db.Model):
    """One restore of a backup into a stack (ADR 0020, "As built: step 3"). Its id is the id of
    the plan that started it, and names its volumes in Incus (`user.corral.restore`,
    `user.corral.replaced`). A restore that did not finish is continued under the same id."""

    __tablename__ = "backup_restore"

    id = db.Column(db.String(36), primary_key=True)
    stack_id = db.Column(db.String(36), db.ForeignKey("stack.id"), nullable=False, index=True)
    backup_id = db.Column(db.String(36), db.ForeignKey("backup.id", ondelete="SET NULL"))
    plan_id = db.Column(db.String(36), db.ForeignKey("plan.id"), nullable=False)   # the last one
    revision = db.Column(db.Integer, nullable=False)
    # running | completed | failed | unknown
    status = db.Column(db.String(16), nullable=False, default="running")
    status_before = db.Column(db.String(16), nullable=False)    # the stack's, when it began
    # The stack's when the restore's latest plan was applied: what a failed import puts back.
    status_at_apply = db.Column(db.String(16), nullable=False)
    # The plan's volumes, each with its project, member and id map, and with `imported` and
    # `placed` as the steps get there.
    volumes = db.Column(db.JSON, nullable=False)
    secrets = db.Column(db.JSON, nullable=False)                # the names it sets, no value
    error = db.Column(db.Text)                                  # redacted
    created_by = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    finished_at = db.Column(db.DateTime(timezone=True))


class Verification(db.Model):
    """One temporary copy of a stack, made from a backup to see whether it starts (ADR 0020, "As
    built: step 5"). Its id is the `user.corral.stack` of everything the copy has in Incus, and
    is no stack's. The row stays; the copy is gone once `removed_at` is set."""

    __tablename__ = "backup_verification"
    __table_args__ = (
        Index("backup_verification_one_copy", "stack_id", unique=True,
              postgresql_where=text("removed_at IS NULL")),
    )

    id = db.Column(db.String(36), primary_key=True)
    stack_id = db.Column(db.String(36), db.ForeignKey("stack.id"), nullable=False, index=True)
    backup_id = db.Column(db.String(36), db.ForeignKey("backup.id", ondelete="SET NULL"),
                          index=True)
    revision = db.Column(db.Integer, nullable=False)            # the backup's
    project = db.Column(db.String(63), nullable=False)
    member = db.Column(db.String(63), nullable=False)
    # One object per volume of the copy: name, pool, size, copy (its name in Incus) and restored;
    # for a restored one also stored, bytes, sha256, idmap, and imported once it is whole.
    volumes = db.Column(db.JSON, nullable=False)
    # running | completed | failed | unknown
    status = db.Column(db.String(16), nullable=False, default="running")
    # What a failure says of the backup itself: `damaged`, `not-ready`, or None for nothing.
    finding = db.Column(db.String(16))
    error = db.Column(db.Text)                                  # redacted
    created_by = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    finished_at = db.Column(db.DateTime(timezone=True))
    removed_at = db.Column(db.DateTime(timezone=True))
