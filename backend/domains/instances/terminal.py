"""
The terminal (ADR 0015): the browser's websocket on one side, an interactive Incus exec on the
other. Keystrokes arrive as binary frames and go to the exec's data stream; a text frame is a
resize, `{"cols": 120, "rows": 40}`, and goes to its control stream. What the shell prints comes
back as binary frames. Nothing typed or printed is logged or stored.

`relay` is the part the graphical console (console.py) shares: two streams joined until either
side, or the Incus operation, ends.
"""

import contextlib
import json
import logging
import threading

from domains.instances import service
from infrastructure.incus import IncusError

SHELL = ["/bin/sh", "-c",
         "if command -v bash >/dev/null 2>&1; then exec bash -l; else exec sh -l; fi"]
ENVIRONMENT = {"TERM": "xterm-256color", "HOME": "/root", "LANG": "C.UTF-8"}
log = logging.getLogger(__name__)


def _size(value, default: int, top: int) -> int:
    try:
        return max(10, min(int(value), top))
    except (TypeError, ValueError):
        return default


def relay(ws, incus, operation, data, control, *, what: str, on_text=None) -> None:
    """Browser binary frames to `data`, `data`'s frames back to the browser, a text frame to
    `on_text`; until one side closes or the operation ends. Closes `data`, and `control` when
    it is given (a console keeps its control stream for every channel)."""
    ended = threading.Event()

    def from_incus():
        try:
            for message in data:
                if not message:
                    break       # an empty frame: the end of output (measured on the shell)
                ws.send(message if isinstance(message, bytes) else message.encode())
        except Exception as error:   # noqa: BLE001 - either side closing ends the session
            log.debug("%s: incus side ended: %s", what, type(error).__name__)
        finally:
            ended.set()
            with contextlib.suppress(Exception):
                ws.close(reason=1000, message="ended")

    def watch():
        """The session also ends when the operation does, whatever the streams do. Incus sends
        an empty frame when a shell exits and keeps the stream open (measured 2026-10-13); the
        operation is the backstop."""
        while not ended.is_set():
            try:
                result = incus.wait(operation, 5)
            except Exception:   # noqa: BLE001 - the client closed under it: the session is over
                break
            if result.outcome.value != "timed_out":
                break
        ended.set()
        with contextlib.suppress(Exception):
            ws.close(reason=1000, message="ended")

    threading.Thread(target=from_incus, daemon=True).start()
    threading.Thread(target=watch, daemon=True).start()
    try:
        while not ended.is_set():
            message = ws.receive(timeout=1)
            if message is None:
                continue
            if isinstance(message, str):
                if on_text:
                    on_text(message)
            else:
                data.send(message)
    except Exception as error:   # noqa: BLE001 - the browser went away
        log.debug("%s: browser side ended: %s", what, type(error).__name__)
    finally:
        ended.set()
        for stream in (data, control):
            if stream is not None:
                with contextlib.suppress(Exception):
                    stream.close()


def serve(ws, project: str, name: str, principal: str, cols, rows) -> None:
    width, height = _size(cols, 100, 500), _size(rows, 30, 200)
    with service._incus() as incus:
        target = service._target(incus, project, name)
        if target.copy_refusal:
            ws.close(reason=4409, message="a temporary copy has no terminal")
            return
        if target.data.get("status") != "Running":
            ws.close(reason=4409, message="the instance is not running")
            return
        try:
            operation = incus.exec_interactive(target.scope, target.owner, name, SHELL,
                                               width=width, height=height,
                                               environment=ENVIRONMENT)
            fds = operation.metadata.get("fds") or {}
            data = incus.operation_websocket(operation, fds["0"])
            control = incus.operation_websocket(operation, fds["control"])
        except (IncusError, KeyError) as error:
            service.record(principal, project, name, "terminal", "failed", str(error))
            ws.close(reason=4502, message="the shell could not be started")
            return
        service.record(principal, project, name, "terminal", "succeeded", "opened")

        def resize(text: str) -> None:
            size = json.loads(text)
            control.send(json.dumps({"command": "window-resize", "args": {
                "width": str(_size(size.get("cols"), width, 500)),
                "height": str(_size(size.get("rows"), height, 200))}}))
        try:
            relay(ws, incus, operation, data, control, what=f"terminal {project}/{name}",
                  on_text=resize)
        finally:
            service.record(principal, project, name, "terminal", "succeeded", "closed")
