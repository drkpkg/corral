"""
/api/v1/cluster/members/<member>: one member's fields, hardware, evacuate and restore. Reads need
`viewer`; every change `admin`, recorded (`member_action`).
"""

from flask import g, jsonify, request

from api import api_v1
from domains.cluster import members
from shared.auth import require_role
from shared.problem_details import ProblemDetailError

BASE = "/cluster/members/<member>"


def _body() -> dict:
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise ProblemDetailError(400, "Expected a JSON object")
    return body


@api_v1.get(BASE)
@require_role("viewer")
def member_get(member):
    return jsonify(members.describe(member))


@api_v1.patch(BASE)
@require_role("admin")
def member_update(member):
    return jsonify(members.update(member, _body(), g.principal.name))


@api_v1.post(f"{BASE}/state")
@require_role("admin")
def member_state(member):
    body = _body()
    return jsonify(members.change_state(member, body.get("action"), g.principal.name,
                                        mode=body.get("mode"), confirm=body.get("confirm")))


@api_v1.get(f"{BASE}/hardware")
@require_role("viewer")
def member_hardware(member):
    return jsonify(members.hardware(member))
