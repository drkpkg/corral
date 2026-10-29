"""
Adding a member (ADR 0001, PLAN 1.4.5): a join token from the cluster, and one command for the
new server.

The command downloads join.sh from corral, checks its sha256 and runs it. The script is the same
file for every join, so its checksum is a constant and it carries no secret: it may be served
without signing in. What differs per join (name, address, the cluster's Incus version, the
member-specific pool and network keys) is in its arguments. The token is shown once, and the
script reads it from the terminal, never from argv or a URL.

`curl -k` is safe here because the checksum, read in the panel over a trusted connection, decides
what runs, and `--proto =https` refuses plain HTTP. An empty or truncated download fails the
check.

Pending joins live in Incus as token operations; corral stores nothing about them.
"""

import hashlib
import ipaddress
import pathlib
import re
import shlex

from infrastructure.incus import IncusError, IncusUnreachable, NotFound
from shared.problem_details import ProblemDetailError

SCRIPT = (pathlib.Path(__file__).parent / "join.sh").read_bytes()
SCRIPT_SHA256 = hashlib.sha256(SCRIPT).hexdigest()
SCRIPT_PATH = "/api/v1/cluster/join.sh"

MEMBER_NAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
_VALUE = re.compile(r'^[^"\\\x00-\x1f]*$')   # join.sh refuses the same: it writes a YAML string


def _unreachable(error: Exception) -> ProblemDetailError:
    return ProblemDetailError(502, "The cluster did not answer", str(error))


def _member_value(incus, member: str, item: dict) -> str:
    """A key's value on `member`, as the default for the new one. A `source` is a path or a disk
    on that host, so it never carries over: empty is a loop file, or Incus' own directory."""
    if item.get("key") == "source":
        return ""
    if item.get("entity") == "storage-pool":
        resource = incus.pool(incus.member_scope(member), item["name"])
    elif item.get("entity") == "network":
        resource = incus.network(incus.scope("default", member), item["name"])
    else:
        return ""
    return str(resource.config.get(item["key"], ""))


def options(incus) -> dict:
    """What the form asks for, and the joins still pending."""
    try:
        cluster = incus.cluster()
        version = incus.server()["environment"]["server_version"]
        member = cluster.get("server_name")
        keys = [{"entity": item["entity"], "name": item["name"], "key": item["key"],
                 "description": item.get("description", ""),
                 "default": _member_value(incus, member, item)}
                for item in cluster.get("member_config") or []]
        pending = incus.join_tokens()
    except (IncusError, IncusUnreachable) as error:
        return {"status": "unknown", "reason": str(error)}
    return {"status": "ok", "incus_version": version, "member_config": keys, "pending": pending,
            "script_sha256": SCRIPT_SHA256}


def _check(incus, name: str, address: str, config: list) -> list[tuple[str, str, str, str]]:
    if not isinstance(name, str) or not MEMBER_NAME.match(name):
        raise ProblemDetailError(422, "Invalid member name",
                                 "Letters, digits and hyphens, at most 63, as a host name.")
    try:
        ipaddress.ip_address(address)
    except (TypeError, ValueError):
        raise ProblemDetailError(422, "Invalid address",
                                 f"{address!r}: the new server's IP address, which every member "
                                 f"reaches on 8443 (ADR 0001)") from None
    if any(m.get("server_name") == name for m in incus.members()):
        raise ProblemDetailError(409, "Already a member", f"{name} is in the cluster already.")
    wanted = {(k["entity"], k["name"], k["key"])
              for k in incus.cluster().get("member_config") or []}
    if not isinstance(config, list):
        raise ProblemDetailError(422, "Invalid member_config", "Expected a list.")
    given = []
    for item in config:
        key = (item.get("entity"), item.get("name"), item.get("key")) if isinstance(item, dict) \
            else None
        value = item.get("value", "") if isinstance(item, dict) else None
        if key not in wanted:
            raise ProblemDetailError(422, "Unknown member key",
                                     f"{key}: the cluster asks only for {sorted(wanted)}")
        if not isinstance(value, str) or not _VALUE.match(value):
            raise ProblemDetailError(422, "Invalid value",
                                     f"{'/'.join(key)}: quotes, backslashes and control "
                                     f"characters are not allowed")
        given.append((*key, value))
    return given


def command(base_url: str, name: str, address: str, version: str,
            config: list[tuple[str, str, str, str]]) -> str:
    url = base_url.rstrip("/") + SCRIPT_PATH
    args = ["--name", name, "--address", address, "--incus", version]
    for entity, obj, key, value in config:
        if value:
            args += ["--set", f"{entity}/{obj}/{key}={value}"]
    return (f"curl --proto '=https' -fsSLk {shlex.quote(url)} -o corral-join.sh && "
            f"echo '{SCRIPT_SHA256}  corral-join.sh' | sha256sum -c - && "
            f"sudo sh corral-join.sh {shlex.join(args)}")


def add(incus, *, name: str, address: str, config: list, base_url: str) -> dict:
    """A join token for `name`, and the command that uses it. A new token for a name that has
    one cancels the old one (Incus does that)."""
    try:
        given = _check(incus, name, address, config)
        version = incus.server()["environment"]["server_version"]
        token = incus.create_join_token(name)
    except (IncusError, IncusUnreachable) as error:
        raise _unreachable(error) from None
    return {"name": token.name, "token": token.token, "expires_at": token.expires_at,
            "command": command(base_url, name, address, version, given),
            "script_sha256": SCRIPT_SHA256}


def revoke(incus, name: str) -> None:
    try:
        found = incus.revoke_join_token(name)
    except NotFound:
        found = False        # it was used or expired between the list and the delete
    except (IncusError, IncusUnreachable) as error:
        raise _unreachable(error) from None
    if not found:
        raise ProblemDetailError(404, "No pending join", f"No join token for {name}.")
