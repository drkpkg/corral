"""
/api/v1/monitor: the live monitor (PLAN 5.2). `GET` answers the samples in memory (ten minutes);
the websocket `/api/v1/monitor/stream` sends them first, then each new one as it is taken.
`/api/v1/events/stream` does the same with Incus's lifecycle events (domains/monitor/events.py).
Viewers may watch. A websocket's Origin must be the panel's own: a browser sends the session
cookie by itself.
"""

import json
import queue

from flask import current_app, g, jsonify, request

from api import api_v1
from domains.monitor.events import feed
from domains.monitor.sampler import INTERVAL, sampler
from infrastructure.websocket import sock
from shared.auth import ROLES, is_root, require_role


@api_v1.get("/monitor")
@require_role("viewer")
def monitor_snapshot():
    return jsonify({"interval": INTERVAL, "samples": sampler(current_app).snapshot()})


def _admitted(ws) -> bool:
    """The handshake is done when a websocket route runs, so a refusal is a close code."""
    origin = request.headers.get("Origin", "")
    if origin.rstrip("/") != request.host_url.rstrip("/"):
        ws.close(reason=4403, message="cross-origin stream")
        return False
    principal = g.get("principal")
    if principal is None:
        ws.close(reason=4401, message="sign in first")
        return False
    if is_root(principal.name) or principal.role not in ROLES:
        ws.close(reason=4403, message="no role")
        return False
    return True


def monitor_stream(ws):
    if not _admitted(ws):
        return
    monitor = sampler(current_app)
    watching, history = monitor.watch()
    try:
        ws.send(json.dumps({"type": "history", "interval": INTERVAL, "samples": history}))
        while ws.connected:
            try:
                sample = watching.get(timeout=1)
            except queue.Empty:
                continue
            ws.send(json.dumps({"type": "sample", "sample": sample}))
    finally:
        monitor.leave(watching)


sock.route("/api/v1/monitor/stream")(monitor_stream)


def events_stream(ws):
    if not _admitted(ws):
        return
    events = feed(current_app)
    watching, history = events.watch()
    try:
        ws.send(json.dumps({"type": "history", "items": history}))
        while ws.connected:
            try:
                item = watching.get(timeout=1)
            except queue.Empty:
                continue
            ws.send(json.dumps({"type": "item", "item": item}))
    finally:
        events.leave(watching)


sock.route("/api/v1/events/stream")(events_stream)
