"""
/api/v1/auth: sign in and out, who am I, the role map and machine tokens (ADR 0011).
"""

from flask import current_app, g, jsonify, make_response, request

from api import api_v1
from domains.identity import roles, sessions, throttle, tokens
from domains.identity.authenticators import KERBEROS
from infrastructure.kerberos import KerberosNotConfigured, KerberosRefused, KerberosUnavailable
from shared.auth import is_root, require_role
from shared.problem_details import ProblemDetailError


def _json() -> dict:
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise ProblemDetailError(400, "Expected a JSON object")
    return body


@api_v1.post("/auth/login")
def login():
    """The panel's form: the password goes to the KDC and is checked against corral's keytab.
    It is never stored, logged or returned (ADR 0011)."""
    origin = request.headers.get("Origin")
    if origin is not None and origin.rstrip("/") != request.host_url.rstrip("/"):
        raise ProblemDetailError(403, "Forbidden", "Cross-origin sign-in.")
    body = _json()
    username, password = str(body.get("username", "")).strip(), body.get("password")
    if not username or not isinstance(password, str) or not password:
        raise ProblemDetailError(422, "Missing user name or password")
    if is_root(username):
        raise ProblemDetailError(403, "Forbidden", "root never signs in to corral.")
    address = request.remote_addr or "-"
    throttle.check(username, address)
    try:
        principal = current_app.extensions[KERBEROS].verify_password(username, password)
    except KerberosRefused as error:
        throttle.failed(username, address)
        detail = str(error) if "expired" in str(error) else "Wrong user name or password."
        raise ProblemDetailError(401, "Sign-in refused", detail) from None
    except KerberosUnavailable:
        raise ProblemDetailError(503, "KDC unreachable",
                                 "The password could not be checked; try again.") from None
    except KerberosNotConfigured as error:
        raise ProblemDetailError(503, "Kerberos is not configured", str(error)) from None
    if is_root(principal):
        raise ProblemDetailError(403, "Forbidden", "root never signs in to corral.")
    role = roles.role_of(principal)
    if role is None:
        raise ProblemDetailError(403, "No role", f"{principal} signed in, but no role is "
                                 f"granted to it. An admin grants one.")
    throttle.succeeded(username)
    token, csrf = sessions.create(principal)
    response = make_response(jsonify({"principal": principal, "role": role,
                                      "csrf_token": csrf}))
    response.set_cookie(sessions.COOKIE, token, max_age=sessions.TTL_SECONDS, httponly=True,
                        secure=True, samesite="Strict", path="/")
    return response


@api_v1.post("/auth/logout")
@require_role("viewer")
def logout():
    token = g.get("session_token")
    if token:
        sessions.destroy(token)
    response = make_response("", 204)
    response.delete_cookie(sessions.COOKIE, path="/", secure=True, httponly=True,
                           samesite="Strict")
    return response


@api_v1.get("/auth/me")
@require_role("viewer")
def me():
    p = g.principal
    answer = {"principal": p.name, "role": p.role, "method": p.method}
    if p.method == "session":
        # The panel keeps the CSRF token in memory only, so a reload asks for it again. A GET
        # from another origin cannot read this answer: no CORS header is ever sent.
        data = sessions.read(g.session_token)
        if data:
            answer["csrf_token"] = data["csrf"]
    return jsonify(answer)


@api_v1.get("/auth/roles")
@require_role("admin")
def list_roles():
    return jsonify(roles.listing())


@api_v1.put("/auth/roles/<path:principal>")
@require_role("admin")
def put_role(principal):
    row = roles.grant(principal, _json().get("role", ""), g.principal.name)
    return jsonify({"principal": row.principal, "role": row.role})


@api_v1.delete("/auth/roles/<path:principal>")
@require_role("admin")
def delete_role(principal):
    roles.revoke(principal)
    return "", 204


@api_v1.get("/auth/tokens")
@require_role("admin")
def list_tokens():
    return jsonify(tokens.listing())


@api_v1.post("/auth/tokens")
@require_role("admin")
def create_token():
    body = _json()
    row, token = tokens.create(str(body.get("name", "")).strip(), body.get("role", ""),
                               body.get("days"), g.principal.name)
    return jsonify({"name": row.name, "role": row.role, "expires_at": row.expires_at.isoformat(),
                    "token": token, "note": "Shown once. corral stores only its hash."}), 201


@api_v1.delete("/auth/tokens/<name>")
@require_role("admin")
def delete_token(name):
    tokens.revoke(name)
    return "", 204
