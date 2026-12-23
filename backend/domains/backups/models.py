from datetime import UTC, datetime

from sqlalchemy import CheckConstraint

from infrastructure.database import db


def _now():
    return datetime.now(UTC)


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
