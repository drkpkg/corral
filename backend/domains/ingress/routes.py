"""
Route files (ADR 0007): one Caddyfile per hostname, written into the member's ingress instance
through the files API, then `caddy validate` and `caddy reload` through exec. The admin API is
never called by corral.

Each file starts with a header naming the stack that owns it. A route step reads the header back
before it overwrites or removes a file, as the ownership guard does for instances (ADR 0009).

Caddy listens inside the container on the cluster's ingress ports, which are also the ports the
proxy devices publish, so the URLs it builds carry the right port. Its automatic HTTP to HTTPS
redirect still dropped the port (measured 2026-10-13: `https://host/` for https_port 9443), so
every route writes its own redirect.
"""

import re

DIRECTORY = "/etc/caddy"
PREFIX = "route-"
SUFFIX = ".caddyfile"
CADDYFILE = f"{DIRECTORY}/Caddyfile"
HEADER = re.compile(r"^# corral stack ([0-9a-f-]{36})\b")
HOSTNAME = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)*"
                      r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
VALIDATE = ["caddy", "validate", "--config", CADDYFILE, "--adapter", "caddyfile"]
RELOAD = ["caddy", "reload", "--config", CADDYFILE, "--adapter", "caddyfile"]
TLS_MODES = ("internal",)     # caddy, edge and tunnel come later (ADR 0007)


def file_path(host: str) -> str:
    return f"{DIRECTORY}/{PREFIX}{host}{SUFFIX}"


def is_route_file(name: str) -> bool:
    return name.startswith(PREFIX) and name.endswith(SUFFIX)


def owner_of(content: bytes | str) -> str | None:
    text = content.decode(errors="replace") if isinstance(content, bytes) else content
    match = HEADER.match(text)
    return match.group(1) if match else None


def _site(host: str, port: int, scheme: str, default: int) -> str:
    return f"{scheme}://{host}" if port == default else f"{scheme}://{host}:{port}"


def url(host: str, https_port: int) -> str:
    return _site(host, https_port, "https", 443)


def render(*, stack_id: str, stack_name: str, host: str, target: str, port: int,
           tls: str, http_port: int, https_port: int) -> str:
    if tls not in TLS_MODES:
        raise ValueError(f"TLS mode {tls!r} is not built yet")
    https_site = url(host, https_port)
    http_site = _site(host, http_port, "http", 80)
    return (
        f"# corral stack {stack_id} ({stack_name}): written by corral, do not edit (ADR 0007)\n"
        f"{https_site} {{\n"
        f"\ttls internal\n"
        f"\treverse_proxy {target}:{port}\n"
        f"}}\n"
        f"{http_site} {{\n"
        f"\tredir {https_site}{{uri}} 308\n"
        f"}}\n"
    )
