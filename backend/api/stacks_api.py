"""
/api/v1/stacks, /api/v1/plans and /api/v1/operations (PLAN 2.2 to 2.5).

Reads need `viewer`. Storing a revision, setting a secret, planning and applying need
`operator`. A manifest travels as YAML text in a JSON body, exactly as written: the revision
keeps it byte for byte (ADR 0004). A secret's value travels only in a request body and is never
returned (ADR 0011, CLAUDE.md).
"""

from flask import g, jsonify, request

from api import api_v1
from domains.backups import schedule
from domains.operations import runner
from domains.operations.models import Operation
from domains.stacks import deletion, service
from domains.stacks.models import Plan, Stack, StackRevision
from infrastructure.database import db
from shared.auth import require_role
from shared.problem_details import ProblemDetailError


def _body() -> dict:
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise ProblemDetailError(400, "Expected a JSON object")
    return body


def _manifest(body: dict) -> str:
    text = body.get("manifest")
    if not isinstance(text, str) or not text.strip():
        raise ProblemDetailError(422, "Missing fields", "manifest (the YAML, as text)")
    return text


@api_v1.post("/stacks/validate")
@require_role("viewer")
def validate_manifest():
    normalized, problems = service.validate(_manifest(_body()))
    if problems:
        return jsonify({"valid": False, "problems": problems}), 422
    return jsonify({"valid": True, "problems": [], "name": normalized["metadata"]["name"],
                    "normalized": normalized})


@api_v1.get("/stacks")
@require_role("viewer")
def list_stacks():
    query = db.select(Stack).order_by(Stack.name)
    if request.args.get("deleted") != "true":
        query = query.filter(Stack.status != "deleted")
    backups = schedule.summaries()
    return jsonify({"stacks": [{**service.describe_stack(s), "backups": backups.get(s.id)}
                               for s in db.session.execute(query).scalars()],
                    "copies_left": schedule.copies_left()})


@api_v1.put("/stacks/<name>")
@require_role("operator")
def put_stack(name):
    body = _body()
    stack, revision, created = service.store_revision(
        name, _manifest(body), body.get("message"), g.principal.name)
    return jsonify({"stack": service.describe_stack(stack),
                    "revision": service.describe_revision(revision),
                    "created": created}), 201 if created else 200


@api_v1.get("/stacks/<name>")
@require_role("viewer")
def get_stack(name):
    return jsonify(service.describe_stack(service.get_stack(name), full=True))


@api_v1.get("/stacks/<name>/revisions")
@require_role("viewer")
def list_revisions(name):
    stack = service.get_stack(name)
    revisions = db.session.execute(db.select(StackRevision).filter_by(stack_id=stack.id)
                                   .order_by(StackRevision.number.desc())).scalars()
    return jsonify({"revisions": [service.describe_revision(r) for r in revisions]})


@api_v1.get("/stacks/<name>/revisions/<int:number>")
@require_role("viewer")
def get_revision(name, number):
    revision = service.revision_of(service.get_stack(name), number)
    return jsonify(service.describe_revision(revision, manifest=True))


@api_v1.put("/stacks/<name>/secrets/<secret>")
@require_role("operator")
def set_secret(name, secret):
    row = service.set_secret(name, secret, _body().get("value"), g.principal.name)
    return jsonify({"name": row.name, "source": row.source, "set": True,
                    "set_by": row.set_by, "set_at": row.set_at.isoformat()})


@api_v1.post("/stacks/<name>/plans")
@require_role("operator")
def create_plan(name):
    body = request.get_json(silent=True) or {}
    revision = body.get("revision")
    if revision is not None and not isinstance(revision, int):
        raise ProblemDetailError(422, "Invalid revision", "revision is a number")
    kind, last_backup = body.get("kind", "apply"), body.get("last_backup")
    if kind == "delete":
        plan = deletion.make_plan(name, g.principal.name, last_backup)
    elif kind != "apply":
        raise ProblemDetailError(422, "Unknown plan kind", "A plan is 'apply' or 'delete'.")
    elif last_backup is not None:
        raise ProblemDetailError(422, "Invalid last_backup", "Only a delete takes a last backup.")
    else:
        plan = service.make_plan(name, g.principal.name, revision)
    return jsonify(service.describe_plan(plan)), 201


@api_v1.get("/plans/<plan_id>")
@require_role("viewer")
def get_plan(plan_id):
    plan = db.session.get(Plan, plan_id)
    if plan is None:
        raise ProblemDetailError(404, "No such plan", f"No plan {plan_id}.")
    return jsonify(service.describe_plan(plan))


@api_v1.post("/plans/<plan_id>/apply")
@require_role("operator")
def apply_plan(plan_id):
    operation = runner.apply_plan(plan_id, g.principal.name)
    return jsonify(service.describe_operation(operation, steps=True)), 202


@api_v1.get("/operations/<int:operation_id>")
@require_role("viewer")
def get_operation(operation_id):
    operation = db.session.get(Operation, operation_id)
    if operation is None:
        raise ProblemDetailError(404, "No such operation", f"No operation {operation_id}.")
    return jsonify(service.describe_operation(operation, steps=True))


@api_v1.post("/operations/<int:operation_id>/resume")
@require_role("operator")
def resume_operation(operation_id):
    return jsonify(service.describe_operation(runner.resume(operation_id), steps=True)), 202
