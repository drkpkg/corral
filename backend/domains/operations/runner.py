"""
Queueing an operation, holding it while it runs, and resuming one whose worker died (ADR 0014).
What the operation does belongs to its domain: JOBS says which job runs each kind, and where.
"""

import importlib
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass

from flask import current_app
from redis.exceptions import LockError

from domains.operations.models import OPEN, Operation, OperationStep
from domains.stacks.models import Plan
from infrastructure.database import db
from infrastructure.queue import LONG, OPERATIONS, enqueue, waiting
from infrastructure.redis import get_redis
from shared.problem_details import ProblemDetailError


@dataclass(frozen=True)
class Job:
    function: str                   # module:function, called with the operation's id
    queue: str
    holds_stack: bool = True        # one such operation per stack at a time (ADR 0005)
    first: bool = False             # goes before what waits in its queue


_STACK = Job("domains.stacks.service:run_operation", OPERATIONS)
_BACKUP = "domains.backups.service:run_operation"
_RESTORE = "domains.backups.restore:run_operation"
_UPKEEP = "domains.backups.upkeep:run_operation"
_VERIFY = "domains.backups.verify:run_operation"
_DELETION = "domains.stacks.deletion:"
JOBS = {
    "apply": _STACK,
    # Its last backup, when it takes one, is the operations before it (`advance`).
    "delete": Job(_DELETION + "run_operation", OPERATIONS),
    "backup": Job(_BACKUP, LONG),
    # These touch only the backup's own copies, so an apply can go on meanwhile (ADR 0020).
    "backup-store": Job(_BACKUP, LONG, holds_stack=False),
    "backup-check": Job(_BACKUP, LONG, holds_stack=False),
    # A temporary copy of the stack, which is no part of it, and the removal of that copy. It runs
    # production's code until it is removed, and holds the network the next copy needs.
    "backup-verify": Job(_VERIFY, LONG, holds_stack=False),
    "verify-clear": Job(_VERIFY, LONG, holds_stack=False, first=True),
    # The weekly prune of a stack's backups, and the deletion of one of them.
    "backup-prune": Job(_UPKEEP, LONG, holds_stack=False),
    "backup-forget": Job(_UPKEEP, LONG, holds_stack=False),
    # A restore holds the stack from its plan's apply to its end: the import may take hours, and
    # the swap after it must find the stack as the plan read it. The swap is on `operations`
    # for the way that worker stops: it lets a running step end (ADR 0020, "As built: step 3").
    "restore-import": Job(_RESTORE, LONG),
    "restore": Job(_RESTORE, OPERATIONS),
    "restore-clear": Job(_RESTORE, OPERATIONS),
}

# Who applies a plan of each kind: module:function, called with the plan's id and the principal.
_RESTORE_PLAN = "domains.backups.restore:apply_plan"
APPLIERS = {"apply": "domains.stacks.service:apply_plan", "delete": _DELETION + "apply_plan",
            "restore": _RESTORE_PLAN, "restore-clear": _RESTORE_PLAN}

# RQ's own limit on the whole job; each step has its own, shorter one.
JOB_MARGIN = 300

# The lock that says a worker is running an operation. It expires 30 s after its worker dies and
# is renewed while the worker lives, so what a dead worker leaves is resumed soon.
LOCK_TTL = 30
LOCK_RENEW = 10


def _named(reference: str):
    module, name = reference.split(":")
    return getattr(importlib.import_module(module), name)


def open_operation(stack_id: str, *, holds_stack: bool = True) -> Operation | None:
    """One of a deletion holds the stack whatever its kind, and is found either way: what it
    backs up is what it is about to destroy."""
    kinds = [kind for kind, job in JOBS.items() if job.holds_stack is holds_stack]
    return db.session.execute(db.select(Operation).filter(
        Operation.stack_id == stack_id, Operation.status.in_(OPEN),
        db.or_(Operation.kind.in_(kinds), Operation.deletion_id.is_not(None)))
        .order_by(Operation.id).limit(1)).scalar_one_or_none()


def open_on(queue_name: str) -> Operation | None:
    """The oldest open operation of a queue, which has one worker and runs one at a time."""
    return db.session.execute(db.select(Operation).filter(
        Operation.status.in_(OPEN), Operation.kind.in_(_kinds(queue_name)))
        .order_by(Operation.id).limit(1)).scalar_one_or_none()


def refuse_if_open(stack, *, holds_stack: bool = True) -> None:
    running = open_operation(stack.id, holds_stack=holds_stack)
    if running is not None:
        raise ProblemDetailError(409, "An operation is open",
                                 f"Operation {running.id} on {stack.name} is {running.status}; "
                                 f"one operation per stack at a time (ADR 0005).",
                                 operation=running.id)


def apply_plan(plan_id: str, principal: str) -> Operation:
    """Apply a plan through the domain that made it."""
    plan = db.session.get(Plan, plan_id)
    if plan is None:
        raise ProblemDetailError(404, "No such plan", f"No plan {plan_id}.")
    return _named(APPLIERS[plan.kind])(plan_id, principal)


def advance(operation: Operation) -> None:
    """What follows an operation that has just ended, in the transaction that ends it: the next
    one of its deletion, or the end of that deletion."""
    if operation.deletion_id is not None:
        _named(_DELETION + "advance")(operation)


def add_steps(operation: Operation, actions: list[dict]) -> None:
    for position, action in enumerate(actions):
        db.session.add(OperationStep(operation_id=operation.id, position=position,
                                     action=action["action"], target=action["target"],
                                     params=action["params"], summary=action["summary"][:255],
                                     timeout_seconds=action["timeout"]))


def _job_id(operation_id: int) -> str:
    return f"operation-{operation_id}-"


def queue(operation: Operation) -> None:
    operation_id, job = operation.id, JOBS[operation.kind]
    budget = db.session.execute(db.select(db.func.sum(OperationStep.timeout_seconds)).filter_by(
        operation_id=operation_id)).scalar() or 0
    enqueue(job.function, operation_id, queue=job.queue,
            job_id=_job_id(operation_id) + uuid.uuid4().hex[:8],
            job_timeout=int(budget) + JOB_MARGIN, first=job.first)


def run_elsewhere(operation: Operation, function: str) -> str | None:
    """Run it with the job that runs its kind now, when that is not `function`. A job that Redis
    kept through an upgrade names the one that ran the kind before."""
    job = JOBS[operation.kind].function
    return None if job == function else _named(job)(operation.id)


_CHAINS = ("restore_id", "deletion_id")      # the operations of one of these follow each other


def queue_following(operation: Operation) -> None:
    """Queue what this operation opened as it ended."""
    same = [column == value for column, value in (
        (getattr(Operation, name), getattr(operation, name))
        for name in (*_CHAINS, "verification_id", "backup_id")) if value is not None]
    if not same:
        return
    following = db.session.execute(db.select(Operation.id).filter(
        Operation.id > operation.id, Operation.status.in_(OPEN), db.or_(*same))
        .order_by(Operation.id)).scalars().all()
    for operation_id in following:
        queue(db.session.get(Operation, operation_id))


def _lock_key(operation_id: int) -> str:
    return f"corral:operation:{operation_id}"


def being_run(operation_id: int) -> bool:
    return bool(get_redis().exists(_lock_key(operation_id)))


def queue_lost(queue_name: str) -> list[int]:
    """Queue again each open operation of this queue that no worker runs and that has no job
    there: Redis did not answer when it was to be queued, or the worker lost it and lives on.
    Its worker may have taken the job at this moment. The second one then finds the operation
    held or ended, and does nothing."""
    return _queue_without_job(queue_name, db.session.execute(db.select(Operation.id).filter(
        Operation.status.in_(OPEN), Operation.kind.in_(_kinds(queue_name)))
        .order_by(Operation.id)).scalars().all())


def queue_lost_handovers(from_queue: str) -> list[int]:
    """The same for what an operation of `from_queue` handed over to another queue."""
    return [operation_id for queue_name in sorted({job.queue for job in JOBS.values()})
            if queue_name != from_queue for operation_id in _queue_without_job(
                queue_name, _handed_over(_kinds(from_queue), _kinds(queue_name)))]


def _kinds(*queues: str) -> list[str]:
    return [kind for kind, job in JOBS.items() if job.queue in queues]


def _queue_without_job(queue_name: str, operations: list[int]) -> list[int]:
    if not operations:
        return []
    jobs = waiting(queue_name)
    lost = [operation_id for operation_id in operations if not being_run(operation_id)
            and not any(job.startswith(_job_id(operation_id)) for job in jobs)]
    for operation_id in lost:
        queue(db.session.get(Operation, operation_id))
    return lost


def resume(operation_id: int) -> Operation:
    """Queue an open operation again, after a worker died with it (steps converge, and a step
    that recorded an Incus operation waits on that one instead of starting another)."""
    operation = db.session.get(Operation, operation_id)
    if operation is None:
        raise ProblemDetailError(404, "No such operation", f"No operation {operation_id}.")
    if operation.status not in OPEN:
        raise ProblemDetailError(409, "Operation finished", f"It is {operation.status}.")
    if being_run(operation_id):
        raise ProblemDetailError(409, "Being run",
                                 f"A worker holds operation {operation_id}. A dead worker's "
                                 f"hold ends {LOCK_TTL} s after it died; try again then.")
    queue(operation)
    return db.session.get(Operation, operation_id)


def _handed_over(kinds: list[str], to: list[str]) -> list[int]:
    """Pending operations of the kinds `to` that an operation of `kinds` opened as it completed.
    The worker that completed it queues the next one, and one that died between the two left it
    to nobody: the other queue's worker has no reason to start again."""
    chained = [getattr(Operation, name) for name in _CHAINS]
    waiting = db.session.execute(db.select(Operation).filter(
        Operation.status == "pending", db.or_(*(column.is_not(None) for column in chained)),
        Operation.kind.in_(to)).order_by(Operation.id)).scalars().all()
    found = []
    for operation in waiting:
        same = [column == value for column, value in (
            (column, getattr(operation, column.key)) for column in chained) if value is not None]
        before = db.session.execute(db.select(Operation).filter(
            db.or_(*same), Operation.id < operation.id)
            .order_by(Operation.id.desc()).limit(1)).scalar_one_or_none()
        if before is not None and before.status == "completed" and before.kind in kinds:
            found.append(operation.id)
    return found


def resume_abandoned(queues=(OPERATIONS, LONG)) -> list[int]:
    """Every open operation of these queues that no worker holds, queued again, and every
    operation that one of these queues handed over to another and never queued. A worker runs
    this when it starts, once a dead predecessor's locks have expired (backend/worker.py)."""
    kinds = _kinds(*queues)
    abandoned = db.session.execute(db.select(Operation.id).filter(
        Operation.status.in_(OPEN), Operation.kind.in_(kinds))
        .order_by(Operation.id)).scalars().all()
    resumed = []
    for operation_id in [*abandoned, *_handed_over(kinds, [k for k in JOBS if k not in kinds])]:
        if not being_run(operation_id):
            queue(db.session.get(Operation, operation_id))
            resumed.append(operation_id)
    return resumed


class Renewer(threading.Thread):
    """Keeps the operation's lock alive while this process runs it."""

    def __init__(self, lock):
        super().__init__(daemon=True)
        self.lock, self.stop = lock, threading.Event()

    def run(self):
        while not self.stop.wait(LOCK_RENEW):
            try:
                self.lock.extend(LOCK_TTL, replace_ttl=True)
            except LockError:
                return


@contextmanager
def held(operation_id: int):
    """Yields whether this process holds the operation: one run per operation at a time."""
    # thread_local=False: the renewer thread extends a lock this thread took.
    lock = get_redis().lock(_lock_key(operation_id), timeout=LOCK_TTL, blocking=False,
                            thread_local=False)
    if not lock.acquire():
        current_app.logger.warning("operation %s is already being run", operation_id)
        yield False
        return
    renewer = Renewer(lock)
    renewer.start()
    try:
        yield True
    finally:
        renewer.stop.set()
        try:
            lock.release()
        except LockError:
            current_app.logger.warning("operation %s outlived its lock", operation_id)
