"""
Where a `tcp` or `http` ready probe runs (ADR 0014). Every member has its own bridge, usually on
the same subnet, so an instance's address means something only on the instance's member. Asked
from another host, it is unreachable, or it is a different instance's address.

- `CorralHost`: corral runs on that member, so its host is on the bridge.
- `MemberIngress`: any other member. The probe runs in the member's ingress instance, which is on
  the same bridge, through the Incus API.
- `PortForward`: the temporary copy a backup is verified in, which nothing on its member reaches.
  Incus opens the port from inside the instance (ADR 0020, "As built: step 5").

The plan chooses, and writes the choice into the step (`params["via"]`): a step without one runs
from corral's host. A new place to probe from is a new class here and a line in `_KINDS`.
"""

import re
import time
from typing import Protocol

from domains.ingress.plan import usable_ingress
from domains.operations.dispatcher import StepContext
from infrastructure import probes
from infrastructure.incus import IncusError, Outcome, Owner

HTTP_TIMEOUT = 5
TCP_TIMEOUT = 3
_STATUS = re.compile(r"^\s*HTTP/\d(?:\.\d)? (\d{3})\b", re.MULTILINE)
_UNREACHABLE = re.compile(r"unreachable|no route to host", re.IGNORECASE)
_REFUSED = re.compile(r"connection refused", re.IGNORECASE)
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


class PortForward:
    """Incus connects from inside the instance, on any member, a VM's too, and answers 500 with
    the reason when it could not. Only a refusal on a running instance is the service's no."""

    def __init__(self, ctx: StepContext, via: dict):
        params, self._ctx, self._name = ctx.step.params, ctx, ctx.step.params["name"]
        self._scope = ctx.incus.scope(params["project"], target=params["member"])
        self._owner = Owner(stack=ctx.extras["stack"], revision=ctx.extras["revision"],
                            copy_of=ctx.extras.get("copy_of"))

    def tcp(self, address: str, port: int) -> tuple[str, str]:
        what = f"tcp {address}:{port} from inside {self._name}"
        return self._through(what, address, port, lambda _: (probes.PASS, f"{what}: accepted"))

    def http(self, address: str, port: int, path: str, expect: int) -> tuple[str, str]:
        what = f"GET http://{address}:{port}{path} from inside {self._name}"
        request = (f"GET {path} HTTP/1.1\r\nHost: {address}:{port}\r\n"
                   f"User-Agent: corral-probe\r\nConnection: close\r\n\r\n").encode()

        def ask(stream) -> tuple[str, str]:
            until, said = time.monotonic() + HTTP_TIMEOUT, b""
            stream.send(request, HTTP_TIMEOUT)
            while b"\n" not in said and len(said) < _LOG_LIMIT:
                left = until - time.monotonic()
                piece = stream.receive(4096, left) if left > 0 else b""
                if not piece:
                    break
                said += piece
            answered = _STATUS.match(said.decode(errors="replace"))
            if not answered:
                return probes.FAIL, f"{what}: no HTTP answer"
            status = int(answered.group(1))
            if status == expect:
                return probes.PASS, f"{what}: {status}"
            return probes.FAIL, f"{what}: {status}, expected {expect}"
        return self._through(what, address, port, ask)

    def _through(self, what: str, address: str, port: int, ask) -> tuple[str, str]:
        try:
            with self._ctx.incus.port_forward(self._scope, self._owner, self._name, address,
                                              port) as stream:
                return ask(stream)
        except TimeoutError:
            return probes.FAIL, f"{what}: no answer in {HTTP_TIMEOUT}s"
        except ConnectionError as error:
            return probes.FAIL, f"{what}: the connection was closed ({error})"
        except IncusError as error:
            refused = _REFUSED.search(error.message) and self._running()
            return probes.FAIL if refused else probes.UNKNOWN, f"{what}: {error.message}"

    def _running(self) -> bool:
        found = self._ctx.incus.find_instance(self._scope, self._name)
        return found is not None and found.data.get("status") == "Running"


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


PORT_FORWARD = {"kind": "port-forward"}
_KINDS = {"member-ingress": MemberIngress, "port-forward": PortForward}


def of(ctx: StepContext) -> Vantage:
    via = ctx.step.params.get("via")
    if not via:
        return CorralHost()
    # The steps stored before there was a second kind do not name theirs.
    return _KINDS[via.get("kind", "member-ingress")](ctx, via)
