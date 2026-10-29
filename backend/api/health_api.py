"""
GET /api/v1/health: is this process up, and can it reach what it depends on?

Each dependency is `ok` or `unknown`, never `down`. A probe that could not complete says
nothing about the dependency, only that it was not read (unknown is not zero, ADR 0005). Any
`unknown` makes the response 503, so a load balancer or the watchdog does not count it as healthy.
"""

from flask import jsonify
from sqlalchemy import text

from api import api_v1
from infrastructure.database import db
from infrastructure.redis import get_redis
from version import __version__


def _probe(check) -> dict:
    try:
        check()
    except Exception as error:  # noqa: BLE001 - any failure to read is "unknown"
        return {"status": "unknown", "reason": type(error).__name__}
    return {"status": "ok"}


@api_v1.get("/health")
def health():
    checks = {
        "database": _probe(lambda: db.session.execute(text("SELECT 1"))),
        "redis": _probe(lambda: get_redis().ping()),
    }
    healthy = all(check["status"] == "ok" for check in checks.values())
    body = {"status": "ok" if healthy else "unknown", "version": __version__, "checks": checks}
    return jsonify(body), 200 if healthy else 503
