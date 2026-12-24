"""
RQ on corral's Redis (ADR 0003). `operations` is run by `corral-worker.service` and `long`
(backups) by `corral-worker-long.service` (backend/worker.py). Long work never goes on
`operations`.

The RQ connection has no socket timeout: a worker blocks on Redis for minutes at a time, which
the app's own client (2 s timeouts, infrastructure/redis.py) would cut.

Tests set `app.extensions[INLINE] = True`, and a job then runs in the request that enqueued it.
"""

import importlib

import redis
from flask import current_app

OPERATIONS = "operations"
LONG = "long"
INLINE = "corral_inline_jobs"
_EXTENSION = "corral_rq_redis"


def init_queue(app) -> None:
    settings = app.extensions["corral_settings"]
    app.extensions[_EXTENSION] = redis.Redis.from_url(settings.redis_url)


def connection(app=None) -> redis.Redis:
    return (app or current_app).extensions[_EXTENSION]


def waiting(queue: str) -> list[str]:
    """The ids of the jobs that no worker has taken yet."""
    from rq import Queue
    return Queue(queue, connection=connection()).job_ids


def enqueue(function: str, *args, queue: str = OPERATIONS, job_id: str, job_timeout: int,
            first: bool = False):
    """Enqueue `module:function(*args)` under a job id that is new each time, `first` before what
    already waits. Whether the work is already being done is the job's own lock to decide, not
    RQ's view of a job: a worker killed mid-job leaves that job "started" in Redis until its
    timeout runs out."""
    module, name = function.split(":")
    if current_app.extensions.get(INLINE):
        getattr(importlib.import_module(module), name)(*args)
        return None
    from rq import Queue
    return Queue(queue, connection=connection()).enqueue(
        f"{module}.{name}", *args, job_id=job_id, job_timeout=job_timeout, at_front=first,
        result_ttl=86400, failure_ttl=7 * 86400)
