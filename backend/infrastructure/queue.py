"""
RQ on corral's Redis (ADR 0003). Phase 2 has one queue, `operations`, run by
`corral-worker.service` (backend/worker.py). Long work (backups, volume copies) will get the
`long` queue and never goes on `operations`.

The RQ connection has no socket timeout: a worker blocks on Redis for minutes at a time, which
the app's own client (2 s timeouts, infrastructure/redis.py) would cut.

Tests set `app.extensions[INLINE] = True`, and a job then runs in the request that enqueued it.
"""

import importlib

import redis
from flask import current_app

OPERATIONS = "operations"
INLINE = "corral_inline_jobs"
_EXTENSION = "corral_rq_redis"


def init_queue(app) -> None:
    settings = app.extensions["corral_settings"]
    app.extensions[_EXTENSION] = redis.Redis.from_url(settings.redis_url)


def connection(app=None) -> redis.Redis:
    return (app or current_app).extensions[_EXTENSION]


def enqueue(function: str, *args, queue: str = OPERATIONS, job_id: str, job_timeout: int):
    """Enqueue `module:function(*args)` under a job id that is new each time. Whether the work
    is already being done is the job's own lock to decide, not RQ's view of a job: a worker
    killed mid-job leaves that job "started" in Redis until its timeout runs out."""
    module, name = function.split(":")
    if current_app.extensions.get(INLINE):
        getattr(importlib.import_module(module), name)(*args)
        return None
    from rq import Queue
    return Queue(queue, connection=connection()).enqueue(
        f"{module}.{name}", *args, job_id=job_id, job_timeout=job_timeout,
        result_ttl=86400, failure_ttl=7 * 86400)
