"""
The stack lifecycle (ADR 0004, ADR 0005): store a revision, set secrets, plan, apply, and settle
the stack when its operation ends. The API and the CLI both come through here.
"""

import json
import logging
import secrets as random
import string
from collections.abc import Callable
from datetime import UTC, datetime

from domains.backups import due, isolation
from domains.cluster.connection import incus_for, registered_cluster
from domains.operations import dispatcher, runner
from domains.operations.models import Operation, OperationStep
from domains.stacks import manifest as manifests
from domains.stacks import names, planner
from domains.stacks.actions import ACTIONS
from domains.stacks.models import Plan, Stack, StackDeletion, StackRevision, StackSecret
from infrastructure.database import db
from shared.encryption import decrypt, encrypt
from shared.problem_details import ProblemDetailError

ALPHABETS = {
    "alnum": string.ascii_letters + string.digits,
    "hex": "0123456789abcdef",
    "base64url": string.ascii_letters + string.digits + "-_",
}


log = logging.getLogger(__name__)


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


def names_of(ids) -> dict[str, str]:
    """id -> name, deleted stacks included."""
    return dict(db.session.execute(
        db.select(Stack.id, Stack.name).filter(Stack.id.in_(list(ids)))).tuples().all())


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


RESERVED = {"ingress-": "are the members' ingress stacks; corral makes them (ADR 0007)",
            **{prefix: "are the temporary copies that backups are verified in (ADR 0020)"
               for prefix in isolation.RESERVED_PREFIXES}}


def store_revision(name: str, text: str, message: str | None, principal: str,
                   role: str | None = None) -> tuple[Stack, StackRevision, bool]:
    """(stack, revision, created). A manifest identical to the latest revision makes no new
    one. `role` is given only by corral itself, for the stacks it makes (the ingress)."""
    normalized, problems = validate(text)
    if problems:
        _refuse(problems)
    reserved = next((prefix for prefix in RESERVED if name.startswith(prefix)), None)
    if reserved and role is None:
        _refuse([{"path": "metadata.name",
                  "message": f"names starting with {reserved} {RESERVED[reserved]}"}])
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
    _set(row, value, principal)
    db.session.commit()
    return row


def _replaced(row: StackSecret) -> list[str]:
    return json.loads(decrypt(row.replaced_encrypted)) if row.replaced_encrypted else []


def _set(row: StackSecret, value: str, set_by: str) -> None:
    before = decrypt(row.value_encrypted) if row.value_encrypted else None
    if before not in (None, value):
        row.replaced_encrypted = encrypt(json.dumps(
            list(dict.fromkeys([*_replaced(row), before]))))
    row.value_encrypted, row.set_by, row.set_at = encrypt(value), set_by, _now()


def secret_values(stack_id: str) -> dict:
    return {row.name: decrypt(row.value_encrypted) for row in db.session.execute(
        db.select(StackSecret).filter_by(stack_id=stack_id)).scalars() if row.value_encrypted}


def every_secret_value(stack_id: str) -> list[str]:
    """What an error must not show: the values, and the ones they replaced."""
    rows = db.session.execute(db.select(StackSecret).filter_by(stack_id=stack_id)).scalars()
    return [*secret_values(stack_id).values(), *(value for row in rows
                                                 for value in _replaced(row))]


def replace_secret_values(stack_id: str, values: dict, set_by: str) -> list[str]:
    """Give these declared secrets the values of a backup, generated ones included (ADR 0020,
    "Restore"): the data restored with them was written under those values. Returns the names
    that changed. The caller commits."""
    rows = {row.name: row for row in db.session.execute(
        db.select(StackSecret).filter_by(stack_id=stack_id)).scalars()}
    undeclared = sorted(set(values) - set(rows))
    if undeclared:
        raise ValueError(f"the stack declares no secret {', '.join(undeclared)}")
    changed = []
    for name, value in sorted(values.items()):
        row = rows[name]
        if row.value_encrypted is not None and decrypt(row.value_encrypted) == value:
            continue
        _set(row, value, set_by)
        changed.append(name)
    return changed


# -- plans --------------------------------------------------------------------------------------

def _compute(incus, cluster, stack: Stack, revision_number: int | None):
    revision = revision_of(stack, revision_number)
    secrets_set = {s.name for s in secret_rows(stack) if s.value_encrypted}
    return planner.plan_apply(incus, cluster, stack, revision, secrets_set)


def make_plan(stack_name: str, principal: str, revision: int | None = None) -> Plan:
    """The plan of an apply. A delete's is domains/stacks/deletion.py."""
    stack = get_stack(stack_name)
    if not stack.latest_revision:
        raise ProblemDetailError(409, "No revision", "Store a manifest first.")
    cluster = registered_cluster()
    with incus_for(cluster) as incus:
        try:
            result = _compute(incus, cluster, stack, revision)
        except planner.PlanRefused as error:
            raise ProblemDetailError(409, "Plan refused", f"{len(error.problems)} problem(s)",
                                     problems=error.problems) from None
    plan = Plan(stack_id=stack.id, kind="apply", member=result.member, document=result.document,
                hash=result.hash, created_by=principal,
                revision=result.document.get("revision"))
    db.session.add(plan)
    db.session.commit()
    return plan


def ready_plan(plan_id: str) -> tuple[Plan, Stack]:
    """The plan and its stack, which is locked from here on."""
    plan = db.session.get(Plan, plan_id)
    if plan is None:
        raise ProblemDetailError(404, "No such plan", f"No plan {plan_id}.")
    stack = db.session.execute(db.select(Stack).filter_by(id=plan.stack_id)
                               .with_for_update()).scalar_one()
    if plan.status != "ready":
        raise ProblemDetailError(409, "Plan not ready", f"This plan is {plan.status}.")
    if stack.status == "deleted":
        raise ProblemDetailError(409, "Stack deleted", f"{stack.name} was deleted.")
    runner.refuse_if_open(stack)
    return plan, stack


def compute_again(plan: Plan, compute: Callable) -> planner.PlanResult:
    """What the plan would be now. Refused unless it is the same plan (ADR 0005)."""
    cluster = registered_cluster()
    with incus_for(cluster) as incus:
        try:
            again = compute(incus, cluster)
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
    return again


def apply_plan(plan_id: str, principal: str) -> Operation:
    plan, stack = ready_plan(plan_id)
    compute_again(plan, lambda incus, cluster: _compute(incus, cluster, stack, plan.revision))
    operation = Operation(stack_id=stack.id, plan_id=plan.id, kind=plan.kind,
                          created_by=principal)
    db.session.add(operation)
    db.session.flush()
    runner.add_steps(operation, plan.document["actions"])
    if not stack.member:
        stack.member = plan.member          # picked once, at create time (ADR 0008)
    stack.status = "applying"
    plan.status = "applied"
    db.session.commit()
    operation_id = operation.id
    runner.queue(operation)
    # An inline job (tests) ends by removing the session; read the operation afresh.
    return db.session.get(Operation, operation_id)


# -- running and settling -----------------------------------------------------------------------

def _record_schedule(stack: Stack) -> None:
    """The clock writes these rows too, on its next turn. Written here, a schedule survives a
    worker that stops before that turn (lab, 2026-12-23)."""
    try:
        with db.session.begin_nested():
            due.record(stack, _now())
    except Exception:   # noqa: BLE001 - the apply is done, and the clock tries again
        log.exception("the schedule of stack %s was not written", stack.id)


def settle(operation: Operation) -> None:
    """The stack's status follows its operation, on success and on failure (ADR 0005, rule 6)."""
    stack = db.session.get(Stack, operation.stack_id)
    plan = db.session.get(Plan, operation.plan_id)
    if operation.status == "completed":
        stack.status = "active"
        stack.applied_revision = plan.revision
        _record_schedule(stack)
    else:
        stack.status = operation.status     # failed | unknown


def run_operation(operation_id: int) -> str:
    """The job (domains/operations/runner.py)."""
    operation = db.session.get(Operation, operation_id)
    if operation is None:
        return "missing"
    # A delete from before ADR 0020 step 5: settled here, it would leave the stack `active`.
    elsewhere = runner.run_elsewhere(operation, f"{__name__}:run_operation")
    if elsewhere is not None:
        return elsewhere
    with runner.held(operation_id) as ours:
        if not ours:
            return "locked"
        try:
            stack = db.session.get(Stack, operation.stack_id)
            plan = db.session.get(Plan, operation.plan_id)
            revision = plan.revision or stack.applied_revision or stack.latest_revision
            values = secret_values(stack.id)
            with incus_for(registered_cluster()) as incus:
                return dispatcher.run(operation.id, actions=ACTIONS, incus=incus,
                                      extras={"stack": stack.id, "revision": revision,
                                              "secrets": lambda: values},
                                      settle=settle, secrets=every_secret_value(stack.id))
        finally:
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
        # What changed the stack last: an applied plan, or a part of a restore or of a deletion.
        # Not a backup.
        last = db.session.execute(db.select(Operation).filter(
            Operation.stack_id == stack.id,
            db.or_(Operation.plan_id.is_not(None), Operation.restore_id.is_not(None),
                   Operation.deletion_id.is_not(None)))
                                  .order_by(Operation.id.desc()).limit(1)).scalar_one_or_none()
        described["last_operation"] = describe_operation(last) if last else None
        described["deletion"] = _last_deletion(stack)
        described["routes"] = (_declared_routes(stack, revision_of(stack).normalized)
                               if stack.latest_revision else [])
    else:
        described["services"] = applied_services(stack)
    return described


def _last_deletion(stack: Stack) -> dict | None:
    """The last delete plan that was applied, and how it goes. None once an apply or the swap of
    a restore came after it: the stack is what that one made of it."""
    deletion = db.session.execute(db.select(StackDeletion).filter_by(stack_id=stack.id).order_by(
        StackDeletion.created_at.desc()).limit(1)).scalar_one_or_none()
    if deletion is None:
        return None
    # One is open at a time, and it is always the last.
    operation = db.session.execute(db.select(db.func.max(Operation.id)).filter_by(
        deletion_id=deletion.id)).scalar()
    if db.session.execute(db.select(Operation.id).filter(
            Operation.stack_id == stack.id, Operation.id > operation,
            Operation.kind.in_(("apply", "restore"))).limit(1)).first() is not None:
        return None
    return {"plan": deletion.id, "status": deletion.status, "asked": deletion.asked,
            "backup": deletion.backup_id, "destroying": deletion.destroying,
            "operation": operation, "error": deletion.error,
            "created_at": deletion.created_at.isoformat(),
            "finished_at": deletion.finished_at.isoformat() if deletion.finished_at else None}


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
            "created_at": plan.created_at.isoformat(), "last_backup": None, **plan.document}


def _next(operation: Operation) -> int | None:
    """The operation to follow after this one (ADR 0020): the next of its deletion or restore,
    or the removal of the copy it made. It is opened as this one ends."""
    if operation.deletion_id is not None:
        same = Operation.deletion_id == operation.deletion_id
    elif operation.restore_id is not None:
        same = Operation.restore_id == operation.restore_id
    elif operation.kind == "backup-verify":
        same = Operation.verification_id == operation.verification_id
    else:
        return None
    return db.session.execute(db.select(db.func.min(Operation.id)).filter(
        same, Operation.id > operation.id)).scalar()


def _stopped(operation: Operation) -> dict | None:
    """How its deletion ended when this operation, the last one of it, did complete: what had to
    follow could not be opened."""
    if operation.deletion_id is None or operation.status != "completed":
        return None
    deletion = db.session.get(StackDeletion, operation.deletion_id)
    last = db.session.execute(db.select(db.func.max(Operation.id)).filter_by(
        deletion_id=deletion.id)).scalar()
    return {"status": deletion.status, "error": deletion.error} \
        if last == operation.id and deletion.status in ("failed", "unknown") else None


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
    described["restore"], described["deletion"] = operation.restore_id, operation.deletion_id
    described["verification"], described["next"] = operation.verification_id, _next(operation)
    described["stopped"] = _stopped(operation)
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
