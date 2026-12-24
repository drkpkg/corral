"""/api/v1/backups: backups, the targets they go to, the recovery key and restores (ADR 0020)."""

from flask import g, jsonify, request

from api import api_v1
from domains.backups import restore, restore_view, service, targets, upkeep, verify
from domains.stacks import service as stacks
from shared.auth import require_role
from shared.problem_details import ProblemDetailError


def _body() -> dict:
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise ProblemDetailError(400, "Expected a JSON object")
    return body


@api_v1.get("/backups/targets")
@require_role("viewer")
def backup_targets():
    return jsonify(targets.overview())


@api_v1.post("/backups/targets")
@require_role("admin")
def create_backup_target():
    body = _body()
    return jsonify(targets.create(
        name=body.get("name"), kind=body.get("kind"), prefix=body.get("prefix"),
        encrypted=body.get("encrypted", True), settings=body.get("settings"),
        principal=g.principal.name)), 201


@api_v1.put("/backups/targets/<name>")
@require_role("admin")
def update_backup_target(name):
    return jsonify(targets.update(name, _body().get("settings")))


@api_v1.post("/backups/targets/<name>/check")
@require_role("admin")
def check_backup_target(name):
    return jsonify(targets.recheck(name))


@api_v1.delete("/backups/targets/<name>")
@require_role("admin")
def delete_backup_target(name):
    targets.delete(name)
    return "", 204


@api_v1.post("/backups/recovery-key")
@require_role("admin")
def download_backup_recovery_key():
    response = jsonify({"recovery_key": targets.download_recovery_key(g.principal.name)})
    response.headers["Cache-Control"] = "no-store"
    return response


@api_v1.get("/backups")
@require_role("viewer")
def list_backups():
    return jsonify(service.every())


@api_v1.get("/stacks/<name>/backups")
@require_role("viewer")
def stack_backups(name):
    return jsonify(service.of_stack(name))


@api_v1.post("/stacks/<name>/backups")
@require_role("operator")
def take_backup(name):
    return jsonify(service.take(name, _body().get("target"), g.principal.name)), 202


@api_v1.post("/backups/<backup_id>/check")
@require_role("operator")
def check_backup(backup_id):
    return jsonify(service.check(backup_id, g.principal.name)), 202


@api_v1.post("/backups/<backup_id>/verify")
@require_role("operator")
def verify_backup(backup_id):
    return jsonify(verify.verify(backup_id, _body(), g.principal.name)), 202


@api_v1.delete("/backups/<backup_id>")
@require_role("admin")
def delete_backup(backup_id):
    return jsonify(upkeep.delete(backup_id, g.principal.name)), 202


# -- restores -------------------------------------------------------------------------------------
# A restore is a plan (ADR 0005): it is read at GET /plans/<id> and applied at POST
# /plans/<id>/apply, like a stack's.

@api_v1.get("/backups/<backup_id>/restore-options")
@require_role("viewer")
def backup_restore_options(backup_id):
    return jsonify(restore_view.options(backup_id))


@api_v1.post("/stacks/<name>/restore-plans")
@require_role("operator")
def create_restore_plan(name):
    plan = restore.make_plan(name, _body(), g.principal.name)
    return jsonify(stacks.describe_plan(plan)), 201


@api_v1.get("/stacks/<name>/restores")
@require_role("viewer")
def stack_restores(name):
    return jsonify(restore_view.of_stack(name))


@api_v1.post("/stacks/<name>/restores/<restore_id>/delete-plans")
@require_role("operator")
def create_restore_clear_plan(name, restore_id):
    plan = restore.make_clear_plan(name, restore_id, g.principal.name)
    return jsonify(stacks.describe_plan(plan)), 201
