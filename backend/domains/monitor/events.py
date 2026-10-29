"""
Incus's lifecycle events, live (`/1.0/events?type=lifecycle`): what happened to which object,
when, on which member and who asked, including changes made outside corral with the `incus` CLI.
One listener in the web process feeds every page that watches (broadcast.py); the last HISTORY
events stay in memory and nothing is stored. corral's own record of what it did stays in its
database (ADR 0015).

Incus does not resend what happened while the listener was away, so every (re)connection and
every loss is an item of its own, `{"kind": "status"}`: a page that sees one reads afresh.
Only the event's action, object and requestor are passed on; its `context` can carry a command
line (`instance-exec`) and is dropped.
"""

import json
import logging
from urllib.parse import parse_qs, urlsplit

from domains.cluster.connection import incus_for, registered_cluster
from domains.cluster.registration import fingerprint
from domains.monitor.broadcast import Broadcast
from infrastructure.database import db

log = logging.getLogger(__name__)

HISTORY = 200
IDLE = 120.0
RETRY = 5.0
RECEIVE = 1.0          # how often the listener looks up from the socket to check it is wanted
KEPT_CONTEXT = ("old_name", "snapshot", "type")


def shape(raw: dict, names: dict[str, str], ours: str) -> dict | None:
    """One lifecycle event as the panel shows it; None for anything else. `names` maps a
    certificate fingerprint to its name in the trust store."""
    if raw.get("type") != "lifecycle":
        return None
    meta = raw.get("metadata") or {}
    source = urlsplit(meta.get("source") or "")
    parts = source.path.split("/")
    requestor = meta.get("requestor") or {}
    user = requestor.get("username") or ""
    context = meta.get("context") or {}
    return {
        "kind": "event", "at": raw.get("timestamp"), "action": meta.get("action"),
        "entity": parts[2] if len(parts) > 2 else None,
        "name": meta.get("name") or (parts[3] if len(parts) > 3 else None),
        "project": meta.get("project") or raw.get("project")
        or (parse_qs(source.query).get("project") or [None])[0],
        "member": raw.get("location") or None,
        "by": "corral" if user == ours else names.get(user, user) or None,
        "protocol": requestor.get("protocol") or None,
        "context": {k: str(context[k]) for k in KEPT_CONTEXT if k in context},
    }


class EventFeed(Broadcast):
    thread_name = "corral-events"

    def keep(self) -> int:
        return HISTORY

    def idle_after(self) -> float:
        return IDLE

    def join_timeout(self) -> float:
        return RECEIVE * 3

    def loop(self) -> None:
        while not self.idle():
            try:
                self.listen()
            except Exception as error:     # noqa: BLE001 - a lost stream is retried, not fatal
                log.warning("incus events: %s", error)
                self.publish({"kind": "status", "status": "unknown",
                              "reason": f"{type(error).__name__}: {error}"})
            finally:
                db.session.remove()
            self.stopping.wait(RETRY)

    def listen(self) -> None:
        cluster = registered_cluster()
        with incus_for(cluster) as incus:
            names = {c.get("fingerprint"): c.get("name") for c in incus.certificates()}
            ours = fingerprint(cluster.client_cert)
            db.session.remove()            # no transaction held while the socket is open
            with incus.events(["lifecycle"]) as stream:
                self.publish({"kind": "status", "status": "connected"})
                while not self.idle():
                    try:
                        message = stream.recv(timeout=RECEIVE)
                    except TimeoutError:
                        continue
                    event = shape(json.loads(message), names, ours)
                    if event:
                        self.publish(event)


_KEY = "corral_event_feed"


def feed(app) -> EventFeed:
    """The app's one event feed. `app` may be `current_app`: the thread needs the real object."""
    app = getattr(app, "_get_current_object", lambda: app)()
    if _KEY not in app.extensions:
        app.extensions[_KEY] = EventFeed(app)
    return app.extensions[_KEY]
