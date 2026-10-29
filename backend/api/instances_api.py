"""
/api/v1/instances/<project>/<name>: any instance, managed or not (ADR 0015). Reads need
`viewer`; state changes, snapshots and backups `operator`; config, restore, rename, move, copy,
rebuild, delete, files, a backup's download and the terminal `admin`. Every write is recorded.
"""

from urllib.parse import quote

from flask import Response, g, jsonify, request, stream_with_context

from api import api_v1
from domains.cluster import members
from domains.instances import console, creation, files, service, terminal
from infrastructure.websocket import sock
from shared.auth import ROLES, is_root, require_role
from shared.problem_details import ProblemDetailError

BASE = "/instances/<project>/<name>"


def _body() -> dict:
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise ProblemDetailError(400, "Expected a JSON object")
    return body


@api_v1.post("/instances")
@require_role("admin")
def create_instance():
    """An instance no stack owns (ADR 0017). The answer's outcome says whether it was made."""
    return jsonify(creation.create(_body(), g.principal.name)), 201


@api_v1.get("/instances/config-keys")
@require_role("viewer")
def instance_config_keys():
    return jsonify({"keys": service.config_keys()})


@api_v1.get(BASE)
@require_role("viewer")
def get_instance(project, name):
    return jsonify(service.describe(project, name))


@api_v1.get("/activity")
@require_role("viewer")
def activity():
    """What happened, newest first: direct instance actions and stack operations, merged."""
    from domains.operations.models import Operation
    from domains.stacks.service import describe_operation
    from infrastructure.database import db
    limit = min(int(request.args.get("limit", 100)), 500)
    events = [{"kind": "instance", **row} for row in service.activity(limit)]
    events += [{"kind": "member", **row} for row in members.activity(limit)]
    for operation in db.session.execute(db.select(Operation).order_by(Operation.id.desc())
                                        .limit(limit)).scalars():
        described = describe_operation(operation)
        events.append({**described, "kind": "operation", "operation_kind": described["kind"],
                       "at": described["created_at"]})
    events.sort(key=lambda e: e["at"], reverse=True)
    return jsonify({"events": events[:limit]})


@api_v1.get(f"{BASE}/console")
@require_role("viewer")
def instance_console(project, name):
    return jsonify({"log": service.console_log(project, name)})


@api_v1.get(f"{BASE}/logs")
@require_role("viewer")
def instance_logs(project, name):
    return jsonify({"logs": service.logs(project, name)})


@api_v1.get(f"{BASE}/logs/<log>")
@require_role("viewer")
def instance_log(project, name, log):
    return jsonify({"log": service.log(project, name, log)})


@api_v1.get(f"{BASE}/history")
@require_role("viewer")
def instance_history(project, name):
    return jsonify({"actions": service.history(project, name)})


@api_v1.post(f"{BASE}/state")
@require_role("operator")
def instance_state(project, name):
    body = _body()
    return jsonify(service.change_state(project, name, body.get("action"), g.principal.name,
                                        force=bool(body.get("force"))))


@api_v1.patch(f"{BASE}/config")
@require_role("admin")
def instance_config(project, name):
    return jsonify(service.update_config(project, name, _body(), g.principal.name))


@api_v1.patch(f"{BASE}/devices")
@require_role("admin")
def instance_devices(project, name):
    return jsonify(service.update_devices(project, name, _body(), g.principal.name))


@api_v1.post(f"{BASE}/delete")
@require_role("admin")
def instance_delete(project, name):
    return jsonify(service.delete(project, name, _body().get("confirm"), g.principal.name))


@api_v1.post(f"{BASE}/rename")
@require_role("admin")
def instance_rename(project, name):
    return jsonify(service.rename(project, name, _body().get("name"), g.principal.name))


@api_v1.post(f"{BASE}/move")
@require_role("admin")
def instance_move(project, name):
    return jsonify(service.move(project, name, _body().get("member"), g.principal.name))


@api_v1.post(f"{BASE}/copy")
@require_role("admin")
def instance_copy(project, name):
    body = _body()
    return jsonify(service.copy(project, name, body.get("name"), body.get("member") or None,
                                g.principal.name))


@api_v1.post(f"{BASE}/rebuild")
@require_role("admin")
def instance_rebuild(project, name):
    body = _body()
    return jsonify(service.rebuild(project, name, body.get("image"), body.get("confirm"),
                                   g.principal.name))


@api_v1.post(f"{BASE}/backups")
@require_role("operator")
def backup_create(project, name):
    body = _body()
    return jsonify(service.create_backup(project, name, body.get("name", ""),
                                         body.get("hours", 24), g.principal.name)), 201


@api_v1.delete(f"{BASE}/backups/<backup>")
@require_role("operator")
def backup_delete(project, name, backup):
    return jsonify(service.delete_backup(project, name, backup, g.principal.name))


@api_v1.get(f"{BASE}/backups/<backup>/export")
@require_role("admin")
def backup_export(project, name, backup):
    """The whole instance, `environment.*` secrets included: admins only."""
    chunks, length = service.export_backup(project, name, backup, g.principal.name)
    headers = {"Content-Disposition": f'attachment; filename="{name}-{backup}.tar.gz"'}
    if length:
        headers["Content-Length"] = length
    return Response(stream_with_context(chunks), mimetype="application/octet-stream",
                    headers=headers)


@api_v1.get(f"{BASE}/files")
@require_role("admin")
def file_stat(project, name):
    return jsonify(files.stat(project, name, request.args.get("path")))


@api_v1.get(f"{BASE}/files/content")
@require_role("admin")
def file_download(project, name):
    chunks, length, base = files.download(project, name, request.args.get("path"),
                                          g.principal.name)
    headers = {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(base)}"}
    if length:
        headers["Content-Length"] = length
    return Response(stream_with_context(chunks), mimetype="application/octet-stream",
                    headers=headers)


@api_v1.put(f"{BASE}/files/content")
@require_role("admin")
def file_upload(project, name):
    if (request.content_length or 0) > files.UPLOAD_LIMIT:
        raise ProblemDetailError(413, "Too large", "At most 64 MiB; use the terminal for more.")
    return jsonify(files.upload(project, name, request.args.get("path"), request.get_data(),
                                request.args.get("mode", "0644"), g.principal.name))


@api_v1.delete(f"{BASE}/files")
@require_role("admin")
def file_delete(project, name):
    return jsonify(files.delete(project, name, request.args.get("path"), g.principal.name))


@api_v1.post(f"{BASE}/snapshots")
@require_role("operator")
def snapshot_create(project, name):
    return jsonify(service.create_snapshot(project, name, _body().get("name", ""),
                                           g.principal.name)), 201


@api_v1.post(f"{BASE}/snapshots/<snapshot>/restore")
@require_role("admin")
def snapshot_restore(project, name, snapshot):
    return jsonify(service.restore_snapshot(project, name, snapshot, _body().get("confirm"),
                                            g.principal.name))


@api_v1.delete(f"{BASE}/snapshots/<snapshot>")
@require_role("operator")
def snapshot_delete(project, name, snapshot):
    return jsonify(service.delete_snapshot(project, name, snapshot, g.principal.name))


def _admin_socket(ws, what: str):
    """The handshake is already done when a websocket route runs, so a refusal is a close code:
    4401 (sign in), 4403 (not allowed). A browser sends the session cookie by itself, so the
    Origin must be the panel's own. The principal when it may go on, else None."""
    origin = request.headers.get("Origin", "")
    if origin.rstrip("/") != request.host_url.rstrip("/"):
        ws.close(reason=4403, message=f"cross-origin {what}")
        return None
    principal = g.get("principal")
    if principal is None:
        ws.close(reason=4401, message="sign in first")
        return None
    if is_root(principal.name) or principal.role not in ROLES or \
            ROLES.index(principal.role) < ROLES.index("admin"):
        ws.close(reason=4403, message=f"the {what} needs the admin role")
        return None
    return principal


def instance_terminal(ws, project, name):
    """4409: not running."""
    principal = _admin_socket(ws, "terminal")
    if principal:
        terminal.serve(ws, project, name, principal.name, request.args.get("cols"),
                       request.args.get("rows"))


def instance_vga(ws, project, name):
    """A VM's graphical console (SPICE): 4409 not running, 4422 not a VM."""
    principal = _admin_socket(ws, "console")
    if principal:
        console.serve(ws, project, name, principal.name)


sock.route(f"/api/v1{BASE}/terminal")(instance_terminal)
sock.route(f"/api/v1{BASE}/vga")(instance_vga)
