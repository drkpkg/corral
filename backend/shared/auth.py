"""
Who is asking, and what they may do (ADR 0011).

Roles are ordered: viewer < operator < admin. Each request runs the registered authenticators
(`app.extensions["corral_authenticators"]`). The first one that recognises the request sets
`g.principal`. The app registers domains/identity/authenticators.py (PLAN 1.2). With none
registered, every protected endpoint answers 401: nothing is reachable by default.

`root`, `root/...` and any principal whose name maps to uid 0 are refused here, before any role
is looked up, whatever an authenticator returns (ADR 0011).
"""

import pwd
from dataclasses import dataclass
from functools import wraps

from flask import current_app, g, request

from shared.problem_details import ProblemDetailError

ROLES = ("viewer", "operator", "admin")
_EXTENSION = "corral_authenticators"


@dataclass(frozen=True)
class Principal:
    name: str
    role: str | None        # None: authenticated, but no role is granted
    method: str = "test"    # token | negotiate | session


def init_auth(app) -> None:
    app.extensions.setdefault(_EXTENSION, [])

    @app.before_request
    def _authenticate():
        g.principal = None
        for authenticate in app.extensions[_EXTENSION]:
            principal = authenticate(request)
            if principal is not None:
                g.principal = principal
                break

    @app.after_request
    def _mutual(response):
        reply = g.get("negotiate_reply")
        if reply:
            response.headers["WWW-Authenticate"] = f"Negotiate {reply}"
        elif response.status_code == 401:
            response.headers.setdefault("WWW-Authenticate", "Negotiate")
        return response


def register_authenticator(app, authenticate) -> None:
    app.extensions[_EXTENSION].append(authenticate)



def is_root(name: str) -> bool:
    primary = name.split("@", 1)[0]
    if primary == "root" or primary.startswith("root/"):
        return True
    try:
        return pwd.getpwnam(primary.split("/", 1)[0]).pw_uid == 0
    except KeyError:
        return False


def require_role(role: str):
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r}")

    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            principal = g.get("principal")
            if principal is None:
                raise ProblemDetailError(401, "Unauthorized", "Sign in first.")
            if is_root(principal.name):
                current_app.logger.warning("refused a request as %s", principal.name)
                raise ProblemDetailError(403, "Forbidden", "root never signs in to corral.")
            if principal.role is None:
                raise ProblemDetailError(403, "Forbidden",
                                         f"No role is granted to {principal.name}.")
            if principal.role not in ROLES or ROLES.index(principal.role) < ROLES.index(role):
                raise ProblemDetailError(403, "Forbidden", f"This needs the {role} role.")
            return view(*args, **kwargs)
        return wrapper
    return decorator
