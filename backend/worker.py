"""
corral's RQ worker (ADR 0003): `python worker.py [queue ...]`, run by corral-worker.service and
corral-worker-long.service.

A SimpleWorker runs each job in this process, inside the app context, one at a time. Operations
are serialised per stack by the database (one open operation per stack, ADR 0005) and per
operation by a Redis lock, so running one job at a time costs nothing that matters yet.

When it starts, it waits until a dead predecessor's locks have expired, then queues again every
open operation of its queues that no worker holds: steps converge, so the operation goes on from
where it stopped.
"""

import logging
import sys
import threading
import time

from rq import Queue, SimpleWorker

from app import create_app
from infrastructure.database import db
from infrastructure.queue import OPERATIONS, connection


def _resume_after_restart(app, queues: list[str]) -> None:
    from domains.operations.runner import LOCK_TTL, resume_abandoned
    time.sleep(LOCK_TTL + 5)
    with app.app_context():
        try:
            resumed = resume_abandoned(queues)
            if resumed:
                logging.getLogger(__name__).warning("resumed abandoned operations %s", resumed)
        finally:
            db.session.remove()


def main(argv: list[str]) -> None:
    app = create_app()
    queues = argv or [OPERATIONS]
    with app.app_context():
        redis = connection(app)
        worker = SimpleWorker([Queue(name, connection=redis) for name in queues],
                              connection=redis)
        logging.getLogger(__name__).info("corral worker on %s", ", ".join(queues))
        threading.Thread(target=_resume_after_restart, args=(app, queues), daemon=True).start()
        try:
            worker.work(with_scheduler=False)
        finally:
            db.session.remove()


if __name__ == "__main__":
    main(sys.argv[1:])
