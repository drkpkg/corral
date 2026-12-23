"""
Where a `tcp` or `http` ready probe runs (ADR 0014). Every member has its own bridge, usually on
the same subnet, so an instance's address means something only on the instance's member. Asked
from another host, it is unreachable, or it is a different instance's address.

- `CorralHost`: corral runs on that member, so its host is on the bridge.
- `MemberIngress`: any other member. The probe runs in the member's ingress instance, which is on
  the same bridge, through the Incus API.

The plan chooses, and writes the choice into the step (`params["via"]`): a step without one runs
from corral's host. A new place to probe from is a new class here and a case in `choose`.
"""

import re
from typing import Protocol

from domains.ingress.plan import usable_ingress
from domains.operations.dispatcher import StepContext
from infrastructure import probes
from infrastructure.incus import Outcome, Owner

HTTP_TIMEOUT = 5
TCP_TIMEOUT = 3
_STATUS = re.compile(r"^\s*HTTP/\d(?:\.\d)? (\d{3})\b", re.MULTILINE)
_UNREACHABLE = re.compile(r"unreachable|no route to host", re.IGNORECASE)
_LOG_LIMIT = 65536      # the first status line counts, and a long header must not push it out


class Vantage(Protocol):
    def tcp(self, address: str, port: int) -> tuple[str, str]: ...

    def http(self, address: str, port: int, path: str, expect: int) -> tuple[str, str]: ...


class CorralHost:
    def tcp(self, address: str, port: int) -> tuple[str, str]:
        return probes.tcp(address, port)

    def http(self, address: str, port: int, path: str, expect: int) -> tuple[str, str]:
        return probes.http(address, port, path, expect)


class MemberIngress:
    """The Caddy image is Alpine: BusyBox `wget` and `nc` are the tools it has. Both report on
    stderr. The address, port and path are arguments, never part of a shell string."""

    def __init__(self, ctx: StepContext, via: dict):
        self._ctx, self._instance = ctx, via["name"]
        self._scope = ctx.incus.scope(via["project"], target=via["member"])
        self._owner = Owner(stack=via["ingress_stack"], revision=0, service="caddy")

    def tcp(self, address: str, port: int) -> tuple[str, str]:
        what = f"tcp {address}:{port} from {self._instance}"
        code, said = self._run(["nc", "-z", "-v", "-w", str(TCP_TIMEOUT), address, str(port)])
        if code == 0:
            return probes.PASS, f"{what}: accepted"
        if code is None or _UNREACHABLE.search(said):
            return probes.UNKNOWN, f"{what}: {_last(said)}"
        return probes.FAIL, f"{what}: refused, or no answer in {TCP_TIMEOUT}s"

    def http(self, address: str, port: int, path: str, expect: int) -> tuple[str, str]:
        url = f"http://{address}:{port}{path}"
        what = f"GET {url} from {self._instance}"
        code, said = self._run(["timeout", str(2 * HTTP_TIMEOUT), "wget", "-q", "-S", "-T",
                                str(HTTP_TIMEOUT), "-O", "/dev/null", url])
        answered = _STATUS.search(said)      # the first: wget follows a redirect, a probe does not
        if answered:
            status = int(answered.group(1))
            if status == expect:
                return probes.PASS, f"{what}: {status}"
            return probes.FAIL, f"{what}: {status}, expected {expect}"
        if code is None or _UNREACHABLE.search(said):
            return probes.UNKNOWN, f"{what}: {_last(said)}"
        return probes.FAIL, f"{what}: {_last(said)}"

    def _run(self, command: list[str]) -> tuple[int | None, str]:
        """(exit code, stderr). No exit code means the command could not run."""
        operation = self._ctx.incus.exec(self._scope, self._owner, self._instance, command)
        result = self._ctx.wait(operation, timeout=min(30.0, self._ctx.remaining()))
        if result.outcome is not Outcome.SUCCESS:
            return None, result.error or result.outcome.value
        log = (result.metadata.get("output") or {}).get("2")
        said = self._ctx.incus.exec_log(self._scope, log, limit=_LOG_LIMIT) if log else ""
        return result.metadata.get("return"), said


def _last(said: str) -> str:
    lines = said.strip().splitlines()
    return lines[-1].strip()[-300:] if lines else "no answer"


def choose(incus, member: str, member_address: str) -> tuple[dict | None, str | None]:
    """(the step's `via`, a problem). Neither means corral's own host."""
    if probes.on_this_host(member_address):
        return None, None
    ingress, problem = usable_ingress(incus, member)
    if problem:
        return None, problem
    return {"project": ingress.stack.project, "member": member, "name": ingress.instance,
            "ingress_stack": ingress.stack.id}, None


def of(ctx: StepContext) -> Vantage:
    via = ctx.step.params.get("via")
    return MemberIngress(ctx, via) if via else CorralHost()
