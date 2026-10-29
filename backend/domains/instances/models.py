from datetime import UTC, datetime

from infrastructure.database import db


def _now():
    return datetime.now(UTC)


class InstanceAction(db.Model):
    """One direct action on an instance (ADR 0015): who, which instance, what, how it ended.
    A terminal's opening and closing are actions; what is typed in it is not recorded."""

    __tablename__ = "instance_action"

    id = db.Column(db.Integer, primary_key=True)
    principal = db.Column(db.String(255), nullable=False)
    project = db.Column(db.String(63), nullable=False)
    instance = db.Column(db.String(63), nullable=False, index=True)
    stack_id = db.Column(db.String(36))          # None for an unmanaged instance
    action = db.Column(db.String(32), nullable=False)
    detail = db.Column(db.String(500))
    outcome = db.Column(db.String(16), nullable=False)    # succeeded | failed | unknown | refused
    message = db.Column(db.Text)
    at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
