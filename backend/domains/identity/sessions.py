"""
Browser sessions in Redis (ADR 0003): an HttpOnly, Secure, SameSite=Strict cookie holding a
random token. Redis keeps only the token's SHA-256, the principal and the CSRF token. The role is
not stored; it is looked up on every request, so a revoked role takes effect at once.
"""

import hashlib
import json
import secrets
import time

from infrastructure.redis import get_redis

COOKIE = "corral_session"
TTL_SECONDS = 12 * 3600


def _key(token: str) -> str:
    return "corral:session:" + hashlib.sha256(token.encode()).hexdigest()


def create(principal: str) -> tuple[str, str]:
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    get_redis().setex(_key(token), TTL_SECONDS,
                      json.dumps({"principal": principal, "csrf": csrf, "created": time.time()}))
    return token, csrf


def read(token: str) -> dict | None:
    raw = get_redis().get(_key(token))
    return json.loads(raw) if raw else None


def destroy(token: str) -> None:
    get_redis().delete(_key(token))
