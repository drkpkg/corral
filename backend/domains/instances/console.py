"""
The graphical console of a running VM (ADR 0015): Incus's SPICE stream (a `console` of type
`vga`) relayed to the browser, where spice-html5 draws it (frontend/public/vga/).

SPICE opens one connection per channel (main, display, inputs, cursor…), each to the same URL.
Incus serves them the way its own CLI does: one console operation, held open by its control
stream, and a new websocket to its data stream for each channel. So the first channel of an
admin on a VM opens a session (the operation and its control stream), the next ones join it,
and the last one to close ends it. Sessions are keyed by who and which instance, so no token
travels in a URL. Bytes only; opening and closing are recorded.
"""

import contextlib
import threading
from dataclasses import dataclass

from domains.instances import service
from domains.instances.terminal import relay
from infrastructure.incus import IncusError


@dataclass
class _Session:
    incus: object
    stack: contextlib.ExitStack
    operation: object
    data_secret: str
    channels: int = 0


_SESSIONS: dict[tuple, _Session] = {}
_LOCK = threading.Lock()


def _open(key: tuple, ws) -> _Session | None:
    principal, project, name = key
    stack = contextlib.ExitStack()
    try:
        incus = stack.enter_context(service._incus())
        target = service._target(incus, project, name)
        if target.copy_refusal:
            ws.close(reason=4409, message="a temporary copy has no console")
            stack.close()
            return None
        if target.data.get("type") != "virtual-machine":
            ws.close(reason=4422, message="only a virtual machine has a graphical console")
            stack.close()
            return None
        if target.data.get("status") != "Running":
            ws.close(reason=4409, message="the instance is not running")
            stack.close()
            return None
        try:
            operation = incus.console_vga(target.scope, target.owner, name, width=0, height=0)
            fds = operation.metadata.get("fds") or {}
            control = incus.operation_websocket(operation, fds["control"])
        except (IncusError, KeyError) as error:
            service.record(principal, project, name, "vga", "failed", str(error))
            ws.close(reason=4502, message="the console could not be opened")
            stack.close()
            return None
        stack.callback(lambda: control.close())
    except BaseException:
        stack.close()
        raise
    service.record(principal, project, name, "vga", "succeeded", "opened")
    return _Session(incus, stack, operation, fds["0"])


def serve(ws, project: str, name: str, principal: str) -> None:
    key = (principal, project, name)
    with _LOCK:
        session = _SESSIONS.get(key)
        if session is None:
            session = _open(key, ws)
            if session is None:
                return
            _SESSIONS[key] = session
        session.channels += 1
    try:
        data = session.incus.operation_websocket(session.operation, session.data_secret)
        relay(ws, session.incus, session.operation, data, None, what=f"vga {project}/{name}")
    except IncusError:
        ws.close(reason=4502, message="the console could not be opened")
    finally:
        with _LOCK:
            session.channels -= 1
            last = session.channels == 0
            if last:
                _SESSIONS.pop(key, None)
        if last:
            with contextlib.suppress(Exception):
                session.stack.close()
            service.record(principal, project, name, "vga", "succeeded", "closed")
