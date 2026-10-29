"""
`${...}` expressions in a manifest (docs/manifest.md, "Interpolation"). These are the only ones;
there are no conditionals and no loops. `$${` is a literal `${`, for shell scripts in `files`.

Rendering happens twice. The plan renders everything except secrets, and keeps `${secret:x}` as
written, so a plan and its hash never hold a secret value. The step that writes to Incus
renders the secrets just before the call (domains/stacks/actions.py).
"""

import re

TOKEN = re.compile(r"\$\$\{|\$\{([^}]*)\}")
SECRET = re.compile(r"^secret:([a-z0-9]([a-z0-9-]{0,18}[a-z0-9])?)$")
SERVICE = re.compile(r"^services\.([a-z0-9]([a-z0-9-]{0,18}[a-z0-9])?)\.(host|ipv4)$")
NAMED = ("stack.name", "stack.member", "stack.member_address", "cluster.domain",
         "cluster.ingress.http_port", "cluster.ingress.https_port")


class InterpolationError(ValueError):
    pass


def expressions(text: str) -> list[str]:
    """Every `${...}` in `text`, without the delimiters. `$${` is not one."""
    return [m.group(1) for m in TOKEN.finditer(text) if m.group(0) != "$${"]


def check(text: str, *, secrets_allowed: bool, secrets: set, services: set) -> list[str]:
    """Why the expressions in `text` are not acceptable ([] when they are)."""
    problems = []
    if re.search(r"\$\{[^}]*$", text.replace("$${", "")):
        problems.append("an unterminated ${")
    for expression in expressions(text):
        secret, service = SECRET.match(expression), SERVICE.match(expression)
        if secret:
            if not secrets_allowed:
                problems.append(f"${{{expression}}}: secrets are allowed only in env and files")
            elif secret.group(1) not in secrets:
                problems.append(f"${{{expression}}}: no secret {secret.group(1)!r} is declared")
        elif service:
            if service.group(1) not in services:
                problems.append(f"${{{expression}}}: no service {service.group(1)!r}")
        elif expression not in NAMED:
            problems.append(f"${{{expression}}} is not an expression corral knows")
    return problems


def secret_names(text: str) -> set:
    return {SECRET.match(e).group(1) for e in expressions(text) if SECRET.match(e)}


def service_names(text: str) -> set:
    return {SERVICE.match(e).group(1) for e in expressions(text) if SERVICE.match(e)}


def render(text: str, values: dict, secrets: dict | None = None) -> str:
    """Replace every expression with its value. With `secrets=None`, `${secret:x}` stays as
    written (and `$${` too, so a second render still sees the escape). A value that is missing
    raises: an expression is never rendered as empty."""
    def replace(match):
        if match.group(0) == "$${":
            return "$${" if secrets is None else "${"
        expression = match.group(1)
        secret = SECRET.match(expression)
        if secret:
            if secrets is None:
                return match.group(0)
            if secret.group(1) not in secrets:
                raise InterpolationError(f"secret {secret.group(1)!r} has no value")
            return secrets[secret.group(1)]
        if values.get(expression) is None:
            raise InterpolationError(f"${{{expression}}} has no value")
        return str(values[expression])
    return TOKEN.sub(replace, text)
