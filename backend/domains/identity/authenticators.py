"""
How a request proves who it is (ADR 0011), tried in this order:

1. `Authorization: Bearer corral_...`: a machine's token.
2. `Authorization: Negotiate ...`: SPNEGO with the user's Kerberos ticket (the CLI). Refused on
   a state-changing method when the request carries `Origin`: a browser sends a ticket by itself,
   so a cross-site form could otherwise act as the user. The panel never uses SPNEGO.
3. The session cookie (the panel). A state-changing method needs `X-CSRF-Token` matching the
   session, and an `Origin` equal to the server's own.

A credential that is presented and wrong is a 401. It never falls through to the next method.
root is refused before roles are looked up.
"""

import hmac

from flask import current_app, g, request

from domains.identity import roles, sessions, tokens
from infrastructure.kerberos import KerberosNotConfigured, KerberosRefused, KerberosUnavailable
from shared.auth import Principal, is_root
from shared.problem_details import ProblemDetailError

UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
KERBEROS = "corral_kerberos"


def _human(name: str, method: str) -> Principal:
    if is_root(name):
        current_app.logger.warning("refused %s sign-in as %s", method, name)
        raise ProblemDetailError(403, "Forbidden", "root never signs in to corral.")
    return Principal(name, roles.role_of(name), method)


def _same_origin() -> bool:
    origin = request.headers.get("Origin")
    return origin is not None and origin.rstrip("/") == request.host_url.rstrip("/")


def bearer(req):
    header = req.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None
    row = tokens.verify(header[len("Bearer "):].strip())
    if row is None:
        raise ProblemDetailError(401, "Unauthorized", "The token is unknown, expired or revoked.")
    return Principal(f"token:{row.name}", row.role, "token")


def negotiate(req):
    header = req.headers.get("Authorization", "")
    if not header.startswith("Negotiate "):
        return None
    if req.method in UNSAFE and req.headers.get("Origin"):
        raise ProblemDetailError(403, "Forbidden", "Negotiate is for the command line; the "
                                 "panel signs in with a session.")
    try:
        name, reply = current_app.extensions[KERBEROS].accept_negotiate(
            header[len("Negotiate "):].strip())
    except KerberosRefused:
        raise ProblemDetailError(401, "Unauthorized", "The Kerberos ticket was refused.") from None
    except (KerberosUnavailable, KerberosNotConfigured) as error:
        raise ProblemDetailError(503, "Kerberos unavailable", str(error)) from None
    g.negotiate_reply = reply
    return _human(name, "negotiate")


def session(req):
    token = req.cookies.get(sessions.COOKIE)
    if not token:
        return None
    data = sessions.read(token)
    if data is None:
        return None   # expired or signed out: anonymous, and require_role answers 401
    if req.method in UNSAFE:
        csrf = req.headers.get("X-CSRF-Token", "")
        if not hmac.compare_digest(csrf, data["csrf"]) or not _same_origin():
            raise ProblemDetailError(403, "Forbidden", "Missing or wrong CSRF token or Origin.")
    g.session_token = token
    return _human(data["principal"], "session")


ALL = (bearer, negotiate, session)
