"""Bearer tokens for machines (ADR 0011). Shown once; stored as SHA-256; always expiring."""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from domains.identity.models import ApiToken
from infrastructure.database import db
from shared.auth import ROLES
from shared.problem_details import ProblemDetailError

PREFIX = "corral_"
MAX_DAYS = 365


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create(name: str, role: str, days: int, created_by: str) -> tuple[ApiToken, str]:
    if role not in ROLES:
        raise ProblemDetailError(422, "Unknown role", f"One of: {', '.join(ROLES)}.")
    if not isinstance(days, int) or not 1 <= days <= MAX_DAYS:
        raise ProblemDetailError(422, "Invalid expiry", f"1 to {MAX_DAYS} days.")
    if db.session.execute(db.select(ApiToken).filter_by(name=name)).scalar_one_or_none():
        raise ProblemDetailError(409, "A token with that name exists")
    token = PREFIX + secrets.token_urlsafe(32)
    row = ApiToken(name=name, token_sha256=_digest(token), role=role, created_by=created_by,
                   expires_at=datetime.now(UTC) + timedelta(days=days))
    db.session.add(row)
    db.session.commit()
    return row, token


def verify(token: str) -> ApiToken | None:
    if not token.startswith(PREFIX):
        return None
    row = db.session.execute(db.select(ApiToken).filter_by(token_sha256=_digest(token))
                             ).scalar_one_or_none()
    now = datetime.now(UTC)
    if row is None or row.revoked_at is not None or row.expires_at <= now:
        return None
    row.last_used_at = now
    db.session.commit()
    return row


def revoke(name: str) -> None:
    row = db.session.execute(db.select(ApiToken).filter_by(name=name)).scalar_one_or_none()
    if row is None:
        raise ProblemDetailError(404, "No such token")
    row.revoked_at = datetime.now(UTC)
    db.session.commit()


def listing() -> list[dict]:
    rows = db.session.execute(db.select(ApiToken).order_by(ApiToken.name)).scalars()
    return [{"name": r.name, "role": r.role, "created_by": r.created_by,
             "created_at": r.created_at.isoformat(), "expires_at": r.expires_at.isoformat(),
             "last_used_at": r.last_used_at.isoformat() if r.last_used_at else None,
             "revoked": r.revoked_at is not None} for r in rows]
