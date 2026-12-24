from datetime import UTC, datetime

from sqlalchemy import UniqueConstraint

from infrastructure.database import db


def _now():
    return datetime.now(UTC)


# pending → running → completed | failed | unknown. `unknown`: a step timed out, or its Incus
# operation vanished and the object could not settle it. It authorises nothing (ADR 0005).
OPERATION_STATUSES = ("pending", "running", "completed", "failed", "unknown")
OPEN = ("pending", "running")

# A skipped step was never run because an earlier one did not succeed. An operation with a
# skipped step is never `completed` (ADR 0005, rule 4).
STEP_STATUSES = ("pending", "running", "succeeded", "failed", "unknown", "skipped")


class Operation(db.Model):
    """An applied plan, a backup or a part of a restore: one step per action, run in order by the
    dispatcher (domains/operations/dispatcher.py). It names its stack and settles the stack's
    status on every outcome (ADR 0005, rule 6)."""

    __tablename__ = "operation"

    id = db.Column(db.Integer, primary_key=True)
    stack_id = db.Column(db.String(36), db.ForeignKey("stack.id"), nullable=False, index=True)
    plan_id = db.Column(db.String(36), db.ForeignKey("plan.id"), unique=True)   # None: a backup
    backup_id = db.Column(db.String(36), db.ForeignKey("backup.id", ondelete="SET NULL"),
                          index=True)
    # Every operation of a restore. Only the first one of a plan carries `plan_id`.
    restore_id = db.Column(db.String(36), db.ForeignKey("backup_restore.id"), index=True)
    # Every operation of a temporary copy: the one that makes it and those that remove it.
    verification_id = db.Column(db.String(36), db.ForeignKey(
        "backup_verification.id", ondelete="SET NULL"), index=True)
    # Every operation of an applied delete plan, its last backup's included.
    deletion_id = db.Column(db.String(36), db.ForeignKey("stack_deletion.id", ondelete="SET NULL"),
                            index=True)
    kind = db.Column(db.String(16), nullable=False)             # operations/runner.py JOBS
    status = db.Column(db.String(16), nullable=False, default="pending")
    error = db.Column(db.Text)                                  # redacted
    created_by = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    started_at = db.Column(db.DateTime(timezone=True))
    finished_at = db.Column(db.DateTime(timezone=True))


class OperationStep(db.Model):
    __tablename__ = "operation_step"
    __table_args__ = (UniqueConstraint("operation_id", "position",
                                       name="operation_step_position"),)

    id = db.Column(db.Integer, primary_key=True)
    operation_id = db.Column(db.Integer, db.ForeignKey("operation.id"), nullable=False)
    position = db.Column(db.Integer, nullable=False)
    action = db.Column(db.String(32), nullable=False)
    target = db.Column(db.String(63), nullable=False)
    params = db.Column(db.JSON, nullable=False)                 # from the plan; no secret
    summary = db.Column(db.String(255), nullable=False)
    status = db.Column(db.String(16), nullable=False, default="pending")
    timeout_seconds = db.Column(db.Integer, nullable=False)
    incus_operation = db.Column(db.String(255))                 # recorded before any wait
    detail = db.Column(db.Text)                                 # redacted
    started_at = db.Column(db.DateTime(timezone=True))
    finished_at = db.Column(db.DateTime(timezone=True))
