from datetime import UTC, datetime

from infrastructure.database import db


def _now():
    return datetime.now(UTC)


class RoleAssignment(db.Model):
    """A Kerberos principal's role. A principal the KDC accepts but that has no row is refused
    (ADR 0011): there is no default role."""

    __tablename__ = "role_assignment"

    id = db.Column(db.Integer, primary_key=True)
    principal = db.Column(db.String(255), nullable=False, unique=True)   # ana@REALM
    role = db.Column(db.String(16), nullable=False)
    granted_by = db.Column(db.String(255), nullable=False)
    granted_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)


class ApiToken(db.Model):
    """A machine's bearer token (the watchdog, scripts). Only its SHA-256 is stored; the token is
    shown once, when it is made. Every token expires."""

    __tablename__ = "api_token"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(63), nullable=False, unique=True)
    token_sha256 = db.Column(db.String(64), nullable=False, unique=True)
    role = db.Column(db.String(16), nullable=False)
    created_by = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False)
    last_used_at = db.Column(db.DateTime(timezone=True))
    revoked_at = db.Column(db.DateTime(timezone=True))
