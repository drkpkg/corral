"""One Redis client per app, built from CORRAL_REDIS_URL."""

import redis
from flask import current_app

_EXTENSION = "corral_redis"


def init_redis(app) -> None:
    settings = app.extensions["corral_settings"]
    app.extensions[_EXTENSION] = redis.Redis.from_url(
        settings.redis_url, socket_connect_timeout=2, socket_timeout=2
    )


def get_redis() -> redis.Redis:
    return current_app.extensions[_EXTENSION]
