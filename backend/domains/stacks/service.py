"""
The stack lifecycle (ADR 0004, ADR 0005): store a revision, set secrets, plan, apply, and settle
the stack when its operation ends. The API and the CLI both come through here.
"""

import secrets as random
import string
import threading
import uuid
from datetime import UTC, datetime

from flask import current_app
from redis.exceptions import LockError

from domains.cluster.connection import incus_for, registered_cluster
from domains.operations import dispatcher
from domains.operations.models import OPEN, Operation, OperationStep
from domains.stacks import manifest as manifests
from domains.stacks import names, planner
from domains.stacks.actions import ACTIONS
from domains.stacks.models import Plan, Stack, StackRevision, StackSecret
from infrastructure.database import db
from infrastructure.queue import enqueue
from infrastructure.redis import get_redis
from shared.encryption import decrypt, encrypt
from shared.problem_details import ProblemDetailError

ALPHABETS = {
    "alnum": string.ascii_letters + string.digits,
    "hex": "0123456789abcdef",
    "base64url": string.ascii_letters + string.digits + "-_",
}
JOB_MARGIN = 300
# The lock that says a worker is running an operation lives LOCK_TTL seconds and is renewed every
# LOCK_RENEW while the worker lives. A killed worker's lock is gone LOCK_TTL seconds later, and
# the operation can be resumed (measured in the lab: a SIGKILLed worker, PLAN 2).
LOCK_TTL = 30
LOCK_RENEW = 10


def _now():
    return datetime.now(UTC)


# -- stacks and revisions -----------------------------------------------------------------------

def find_stack(name: str, *, lock: bool = False) -> Stack | None:
    query = db.select(Stack).filter(Stack.name == name, Stack.status != "deleted")
    if lock:
        query = query.with_for_update()
    return db.session.execute(query).scalar_one_or_none()


def get_stack(name: str, *, lock: bool = False) -> Stack:
    stack = find_stack(name, lock=lock)
    if stack is None:
        raise ProblemDetailError(404, "No such stack", f"No stack named {name!r}.")
    return stack


def revision_of(stack: Stack, number: int | None = None) -> StackRevision:
    number = number or stack.latest_revision
    revision = db.session.execute(db.select(StackRevision).filter_by(
        stack_id=stack.id, number=number)).scalar_one_or_none()
    if revision is None:
        raise ProblemDetailError(404, "No such revision", f"{stack.name} has no revision {number}.")
    return revision


def validate(text: str) -> tuple[dict | None, list[dict]]:
    normalized, problems = manifests.validate(text)
    return normalized, [p.to_dict() for p in problems]


def _refuse(problems: list[dict], title="Invalid manifest"):
    raise ProblemDetailError(422, title, f"{len(problems)} problem(s)", problems=problems)


def _name_collisions(stack_id: str | None, wanted: set) -> list[dict]:
    """The derived names of every other live stack's latest revision (ADR 0009). Incus is
    checked by the plan; this catches two stacks that have not been applied yet."""
    problems = []
    others = db.session.execute(db.select(Stack).filter(Stack.status != "deleted")).scalars()
    for other in others:
        if other.id == stack_id or not other.latest_revision:
            continue
        theirs = names.derived(revision_of(other).normalized)
        for kind, name in sorted(wanted & theirs):
            problems.append({"path": "metadata.name",
                             "message": f"the {kind} name {name} is also derived by stack "
                                        f"{other.name}"})
    return problems


def _create_secrets(stack: Stack, normalized: dict) -> None:
    existing = {s.name for s in db.session.execute(
        db.select(StackSecret).filter_by(stack_id=stack.id)).scalars()}
    for name, declaration in (normalized["spec"].get("secrets") or {}).items():
        if name in existing:
            continue        # a generated secret is read, never regenerated (ADR 0004)
        if "generate" in declaration:
            spec = declaration["generate"]
            value = "".join(random.choice(ALPHABETS[spec["alphabet"]])
                            for _ in range(spec["length"]))
            db.session.add(StackSecret(stack_id=stack.id, name=name, source="generate",
                                       value_encrypted=encrypt(value), set_by="generated",
                                       set_at=_now()))
        else:
            db.session.add(StackSecret(stack_id=stack.id, name=name, source="provided"))


RESERVED_PREFIX = "ingress-"     # the members' ingress stacks (ADR 0007)


def store_revision(name: str, text: str, message: str | None, principal: str,
                   role: str | None = None) -> tuple[Stack, StackRevision, bool]:
    """(stack, revision, created). A manifest identical to the latest revision makes no new
    one. `role` is given only by corral itself, for the stacks it makes (the ingress)."""
    normalized, problems = validate(text)
    if problems:
        _refuse(problems)
    if name.startswith(RESERVED_PREFIX) and role is None:
        _refuse([{"path": "metadata.name", "message": f"names starting with {RESERVED_PREFIX} "
                  f"are the members' ingress stacks; corral makes them (ADR 0007)"}])
    if normalized["metadata"]["name"] != name:
        _refuse([{"path": "metadata.name", "message": f"the manifest names "
                  f"{normalized['metadata']['name']!r}, not {name!r}"}])
    stack = find_stack(name, lock=True)
    collisions = _name_collisions(stack.id if stack else None, names.derived(normalized))
    if collisions:
        _refuse(collisions, "Derived names collide")
    digest = manifests.digest(normalized)
    project = normalized["metadata"]["project"]
    if stack is None:
        stack = Stack(name=name, project=project, created_by=principal, role=role)
        db.session.add(stack)
        db.session.flush()
    else:
        latest = revision_of(stack) if stack.latest_revision else None
        if latest is not None and latest.digest == digest and latest.manifest == text:
            return stack, latest, False
        if project != stack.project:
            if stack.applied_revision is not None:
                _refuse([{"path": "metadata.project", "message": f"the stack lives in project "
                          f"{stack.project}; moving it comes with PLAN 6.3"}])
            stack.project = project
    stack.latest_revision += 1
    revision = StackRevision(stack_id=stack.id, number=stack.latest_revision, manifest=text,
                             normalized=normalized, digest=digest, message=message,
                             author=principal)
    db.session.add(revision)
    _create_secrets(stack, normalized)
    db.session.commit()
    return stack, revision, True


# -- secrets ------------------------------------------------------------------------------------

def secret_rows(stack: Stack) -> list[StackSecret]:
    return db.session.execute(db.select(StackSecret).filter_by(stack_id=stack.id)
                              .order_by(StackSecret.name)).scalars().all()


def set_secret(stack_name: str, secret_name: str, value: str, principal: str) -> StackSecret:
    stack = get_stack(stack_name)
    row = db.session.execute(db.select(StackSecret).filter_by(
        stack_id=stack.id, name=secret_name)).scalar_one_or_none()
    if row is None:
        raise ProblemDetailError(404, "No such secret",
                                 f"{stack_name} declares no secret {secret_name!r}.")
    if row.source != "provided":
        raise ProblemDetailError(409, "Generated secret",
                                 "A generated secret is never set by hand; rotating it is its "
                                 "own operation (docs/manifest.md).")
    if not isinstance(value, str) or not value:
        raise ProblemDetailError(422, "Empty value", "A secret's value cannot be empty.")
    row.value_encrypted = encrypt(value)
    row.set_by = principal
    row.set_at = _now()
    db.session.commit()
    return row


def _secret_values(stack_id: str) -> dict:
    return {row.name: decrypt(row.value_encrypted) for row in db.session.execute(
        db.select(StackSecret).filter_by(stack_id=stack_id)).scalars() if row.value_encrypted}


# -- plans --------------------------------------------------------------------------------------

def _compute(incus, cluster, stack: Stack, kind: str, revision_number: int | None):
    if kind == "delete":
        return planner.plan_delete(incus, stack)
    revision = revision_of(stack, revision_number)
    secrets_set = {s.name for s in secret_rows(stack) if s.value_encrypted}
    return planner.plan_apply(incus, cluster, stack, revision, secrets_set)


def make_plan(stack_name: str, kind: str, principal: str, revision: int | None = None) -> Plan:
    if kind not in ("apply", "delete"):
        raise ProblemDetailError(422, "Unknown plan kind", "A plan is 'apply' or 'delete'.")
    stack = get_stack(stack_name)
    if kind == "apply" and not stack.latest_revision:
        raise ProblemDetailError(409, "No revision", "Store a manifest first.")
    cluster = registered_cluster()
    with incus_for(cluster) as incus:
        try:
            result = _compute(incus, cluster, stack, kind, revision)
        except planner.PlanRefused as error:
            raise ProblemDetailError(409, "Plan refused", f"{len(error.problems)} problem(s)",
                                     problems=error.problems) from None
    plan = Plan(stack_id=stack.id, kind=kind, member=result.member, document=result.document,
                hash=result.hash, created_by=principal,
                revision=result.document.get("revision"))
    db.session.add(plan)
    db.session.commit()
    return plan


def apply_plan(plan_id: str, principal: str) -> Operation:
    plan = db.session.get(Plan, plan_id)
    if plan is None:
        raise ProblemDetailError(404, "No such plan", f"No plan {plan_id}.")
    stack = db.session.execute(db.select(Stack).filter_by(id=plan.stack_id)
                               .with_for_update()).scalar_one()
    if plan.status != "ready":
        raise ProblemDetailError(409, "Plan not ready", f"This plan is {plan.status}.")
    if stack.status == "deleted":
        raise ProblemDetailError(409, "Stack deleted", f"{stack.name} was deleted.")
    running = db.session.execute(db.select(Operation).filter(
        Operation.stack_id == stack.id, Operation.status.in_(OPEN))).scalar_one_or_none()
    if running is not None:
        raise ProblemDetailError(409, "An operation is open",
                                 f"Operation {running.id} on {stack.name} is {running.status}; "
                                 f"one operation per stack at a time (ADR 0005).",
                                 operation=running.id)
    cluster = registered_cluster()
    with incus_for(cluster) as incus:
        try:
            again = _compute(incus, cluster, stack, plan.kind, plan.revision)
        except planner.PlanRefused as error:
            plan.status = "stale"
            db.session.commit()
            raise ProblemDetailError(409, "Plan refused now",
                                     "What the plan was made from changed; plan again.",
                                     problems=error.problems) from None
    if again.hash != plan.hash:
        plan.status = "stale"
        db.session.commit()
        raise ProblemDetailError(409, "Plan is stale",
                                 "The revision, the secrets or what Incus holds changed since "
                                 "this plan was made. Plan again and read it (ADR 0005).")
    operation = Operation(stack_id=stack.id, plan_id=plan.id, kind=plan.kind,
                          created_by=principal)
    db.session.add(operation)
    db.session.flush()
    for position, action in enumerate(plan.document["actions"]):
        db.session.add(OperationStep(operation_id=operation.id, position=position,
                                     action=action["action"], target=action["target"],
                                     params=action["params"], summary=action["summary"][:255],
                                     timeout_seconds=action["timeout"]))
    if plan.kind == "apply" and not stack.member:
        stack.member = plan.member          # picked once, at create time (ADR 0008)
    stack.status = "applying" if plan.kind == "apply" else "deleting"
    plan.status = "applied"
    db.session.commit()
    operation_id = operation.id
    _enqueue(operation)
    # An inline job (tests) ends by removing the session; read the operation afresh.
    return db.session.get(Operation, operation_id)


def _job_timeout(operation: Operation) -> int:
    budget = db.session.execute(db.select(db.func.sum(OperationStep.timeout_seconds)).filter_by(
        operation_id=operation.id)).scalar() or 0
    return int(budget) + JOB_MARGIN


def _enqueue(operation: Operation) -> None:
    operation_id, timeout = operation.id, _job_timeout(operation)
    enqueue("domains.stacks.service:run_operation", operation_id,
            job_id=f"operation-{operation_id}-{uuid.uuid4().hex[:8]}", job_timeout=timeout)


def _lock_key(operation_id: int) -> str:
    return f"corral:operation:{operation_id}"


def being_run(operation_id: int) -> bool:
    return bool(get_redis().exists(_lock_key(operation_id)))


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
    _enqueue(operation)
    return db.session.get(Operation, operation_id)


def resume_abandoned() -> list[int]:
    """Every open operation no worker holds, queued again. The worker runs this when it starts,
    once a dead predecessor's locks have expired (backend/worker.py)."""
    resumed = []
    for operation in db.session.execute(db.select(Operation).filter(
            Operation.status.in_(OPEN)).order_by(Operation.id)).scalars().all():
        if not being_run(operation.id):
            _enqueue(operation)
            resumed.append(operation.id)
    return resumed


class _Renewer(threading.Thread):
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


# -- running and settling -----------------------------------------------------------------------

def settle(operation: Operation) -> None:
    """The stack's status follows its operation, on success and on failure (ADR 0005, rule 6)."""
    stack = db.session.get(Stack, operation.stack_id)
    plan = db.session.get(Plan, operation.plan_id)
    if operation.status == "completed":
        if operation.kind == "apply":
            stack.status = "active"
            stack.applied_revision = plan.revision
        else:
            stack.status = "deleted"        # the name is free again (ADR 0005, rule 8)
            stack.deleted_at = _now()
            for row in secret_rows(stack):
                db.session.delete(row)
    else:
        stack.status = operation.status     # failed | unknown


def run_operation(operation_id: int) -> str:
    """The job (infrastructure/queue.py). One run per operation at a time."""
    operation = db.session.get(Operation, operation_id)
    if operation is None:
        return "missing"
    # thread_local=False: the renewer thread extends a lock this thread took.
    lock = get_redis().lock(_lock_key(operation_id), timeout=LOCK_TTL, blocking=False,
                            thread_local=False)
    if not lock.acquire():
        current_app.logger.warning("operation %s is already being run", operation_id)
        return "locked"
    renewer = _Renewer(lock)
    renewer.start()
    try:
        stack = db.session.get(Stack, operation.stack_id)
        plan = db.session.get(Plan, operation.plan_id)
        revision = plan.revision or stack.applied_revision or stack.latest_revision
        values = _secret_values(stack.id)
        with incus_for(registered_cluster()) as incus:
            return dispatcher.run(operation.id, actions=ACTIONS, incus=incus,
                                  extras={"stack": stack.id, "revision": revision,
                                          "secrets": lambda: values},
                                  settle=settle, secrets=list(values.values()))
    finally:
        renewer.stop.set()
        try:
            lock.release()
        except LockError:
            current_app.logger.warning("operation %s outlived its lock", operation_id)
        db.session.remove()


# -- what the API shows -------------------------------------------------------------------------

def describe_stack(stack: Stack, *, full: bool = False) -> dict:
    described = {
        "id": stack.id, "name": stack.name, "project": stack.project, "member": stack.member,
        "role": stack.role, "status": stack.status, "latest_revision": stack.latest_revision,
        "applied_revision": stack.applied_revision, "created_by": stack.created_by,
        "created_at": stack.created_at.isoformat(),
    }
    if full:
        described["secrets"] = [{"name": s.name, "source": s.source,
                                 "set": s.value_encrypted is not None, "set_by": s.set_by,
                                 "set_at": s.set_at.isoformat() if s.set_at else None}
                                for s in secret_rows(stack)]
        last = db.session.execute(db.select(Operation).filter_by(stack_id=stack.id)
                                  .order_by(Operation.id.desc()).limit(1)).scalar_one_or_none()
        described["last_operation"] = describe_operation(last) if last else None
        described["routes"] = (_declared_routes(stack, revision_of(stack).normalized)
                               if stack.latest_revision else [])
    else:
        described["services"] = applied_services(stack)
    return described


def _declared_routes(stack: Stack, manifest: dict) -> list[dict]:
    """The routes `manifest` declares, with their URL, as far as they render."""
    from domains.cluster.models import Cluster
    from domains.ingress import routes as route_files
    from domains.stacks import interpolation
    cluster = db.session.execute(db.select(Cluster)).scalar_one_or_none()
    if cluster is None:
        return []
    values = {"cluster.domain": cluster.domain, "stack.name": stack.name}
    found = []
    for service_name, service in manifest["spec"]["services"].items():
        for route in service.get("routes") or []:
            try:
                host = interpolation.render(route["host"], values, {})
            except interpolation.InterpolationError:
                host = route["host"]
            found.append({"service": service_name, "host": host, "port": route["port"],
                          "url": route_files.url(host, cluster.ingress_https_port),
                          "display": route.get("display")})
    return found


def applied_services(stack: Stack) -> list[dict]:
    """What the cluster map draws of a stack (docs/design.md, "Mapa"): each service of the
    applied revision, the instances it may be (both slots of a blue-green one), the services it
    names in `env` and `files`, and its routes. Nothing until a revision has been applied: the
    map shows what runs, not what is written."""
    if stack.applied_revision is None:
        return []
    from domains.stacks import interpolation
    manifest = revision_of(stack, stack.applied_revision).normalized
    routes = _declared_routes(stack, manifest)
    services = []
    for name, service in manifest["spec"]["services"].items():
        texts = [v for v in (service.get("env") or {}).values() if isinstance(v, str)]
        texts += [f.get("content") or "" for f in service.get("files") or []]
        refs = set().union(*(interpolation.service_names(t) for t in texts)) - {name}
        slots = ("a", "b") if service.get("update") == "blue-green" else (None,)
        services.append({
            "name": name,
            "instances": [names.instance_name(stack.name, name, slot) for slot in slots],
            "refs": sorted(refs),
            "routes": [r for r in routes if r["service"] == name],
        })
    return services


def describe_revision(revision: StackRevision, *, manifest: bool = False) -> dict:
    described = {"number": revision.number, "digest": revision.digest,
                 "message": revision.message, "author": revision.author,
                 "created_at": revision.created_at.isoformat()}
    if manifest:
        described["manifest"] = revision.manifest
    return described


def describe_plan(plan: Plan) -> dict:
    return {"id": plan.id, "kind": plan.kind, "status": plan.status, "hash": plan.hash,
            "member": plan.member, "revision": plan.revision, "created_by": plan.created_by,
            "created_at": plan.created_at.isoformat(), **plan.document}


def describe_operation(operation: Operation, *, steps: bool = False) -> dict:
    described = {"id": operation.id, "kind": operation.kind, "status": operation.status,
                 "plan": operation.plan_id, "error": operation.error,
                 "created_by": operation.created_by,
                 "created_at": operation.created_at.isoformat(),
                 "started_at": operation.started_at.isoformat() if operation.started_at else None,
                 "finished_at": operation.finished_at.isoformat()
                 if operation.finished_at else None}
    stack = db.session.get(Stack, operation.stack_id)
    described["stack"] = stack.name if stack else None
    if steps:
        described["steps"] = [{
            "position": s.position, "action": s.action, "target": s.target,
            "summary": s.summary, "status": s.status, "detail": s.detail,
            "timeout": s.timeout_seconds, "incus_operation": s.incus_operation,
            "started_at": s.started_at.isoformat() if s.started_at else None,
            "finished_at": s.finished_at.isoformat() if s.finished_at else None,
        } for s in db.session.execute(db.select(OperationStep).filter_by(
            operation_id=operation.id).order_by(OperationStep.position)).scalars()]
    return described
