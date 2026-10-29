"""
Incus's lifecycle events, live (domains/monitor/events.py): what is passed on and what is
dropped, who asked, one listener for every watcher, a lost stream as an item of its own, and the
websocket to the panel.
"""

import contextlib
import json
import queue
import time

import pytest
from flask import g

from domains.cluster.registration import fingerprint
from domains.monitor import events
from infrastructure.incus import IncusClient
from shared.auth import Principal
from tests.domains.stacks.conftest import LAB_CERT
from tests.domains.stacks.test_monitor import FakeWs

pytestmark = pytest.mark.postgres
OURS = fingerprint(LAB_CERT)


def lifecycle(action, source, user="root", protocol="unix", **context):
    """In the shape of Incus's events (doc/events.md, 7.5.1)."""
    return {"type": "lifecycle", "timestamp": "2026-10-13T10:00:00Z", "location": "node01",
            "metadata": {"action": action, "source": source, "context": context,
                         "requestor": {"username": user, "protocol": protocol}}}


def test_an_event_names_its_object_and_who_asked():
    shown = events.shape(lifecycle("instance-snapshot-created",
                                   "/1.0/instances/dns/snapshots/s1?project=lab",
                                   user=OURS, protocol="tls", snapshot="s1"), {}, OURS)
    assert shown == {"kind": "event", "at": "2026-10-13T10:00:00Z",
                     "action": "instance-snapshot-created", "entity": "instances", "name": "dns",
                     "project": "lab", "member": "node01", "by": "corral", "protocol": "tls",
                     "context": {"snapshot": "s1"}}
    other = events.shape(lifecycle("instance-started", "/1.0/instances/dns", user="ab" * 32,
                                   protocol="tls"), {"ab" * 32: "workstation"}, OURS)
    assert other["by"] == "workstation"


def test_a_command_line_never_leaves_the_server():
    shown = events.shape(lifecycle("instance-exec", "/1.0/instances/db",
                                   command=["sh", "-c", "PGPASSWORD=s3cr3t psql"]), {}, OURS)
    assert "s3cr3t" not in json.dumps(shown)
    assert events.shape({"type": "logging", "metadata": {"message": "x"}}, {}, OURS) is None


class FakeStream:
    def __init__(self, messages, then=TimeoutError):
        self.messages, self.then = list(messages), then

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def recv(self, timeout=None):
        if self.messages:
            return json.dumps(self.messages.pop(0))
        time.sleep(timeout or 0)
        raise self.then()


def collect(q, count, seconds=3.0):
    items, deadline = [], time.time() + seconds
    while len(items) < count and time.time() < deadline:
        with contextlib.suppress(queue.Empty):
            items.append(q.get(timeout=0.1))
    return items


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(events, "RECEIVE", 0.05)
    monkeypatch.setattr(events, "RETRY", 0.05)
    monkeypatch.setattr(events, "IDLE", 0.1)


def test_one_listener_feeds_every_watcher(stacks_app, sim, fast, monkeypatch):
    streams = []

    def opened(self, types):
        assert types == ["lifecycle"]
        streams.append(FakeStream([lifecycle("instance-started", "/1.0/instances/dns")]))
        return streams[-1]
    monkeypatch.setattr(IncusClient, "events", opened)
    feed = events.feed(stacks_app)
    a, _ = feed.watch()
    b, _ = feed.watch()
    got_a, got_b = collect(a, 2), collect(b, 2)
    assert [i["kind"] for i in got_a] == ["status", "event"] and got_a == got_b
    assert got_a[1]["by"] == "root" and len(streams) == 1
    late, history = feed.watch()
    assert [i["kind"] for i in history] == ["status", "event"]
    for q in (a, b, late):
        feed.leave(q)


def test_a_lost_stream_is_said_and_retried(stacks_app, sim, fast, monkeypatch):
    opened = []

    def lost(self, types):
        opened.append(1)
        return FakeStream([], then=ConnectionError)
    monkeypatch.setattr(IncusClient, "events", lost)
    feed = events.feed(stacks_app)
    q, _ = feed.watch()
    statuses = [i["status"] for i in collect(q, 4)]
    assert statuses[:2] == ["connected", "unknown"] and len(opened) >= 2
    feed.leave(q)


def test_the_panel_stream_sends_history_then_items(stacks_app, sim, fast, monkeypatch):
    from api.monitor_api import events_stream
    monkeypatch.setattr(IncusClient, "events", lambda self, types: FakeStream(
        [lifecycle("instance-stopped", "/1.0/instances/dns")]))
    with stacks_app.test_request_context("/api/v1/events/stream", base_url="https://localhost",
                                         headers={"Origin": "https://localhost"}):
        g.principal = Principal("eva@HOME", "viewer", "session")
        ws = FakeWs(frames=2)
        events_stream(ws)
    assert [frame["type"] for frame in ws.sent] == ["history", "item", "item"]
    assert ws.sent[-1]["item"]["action"] == "instance-stopped"
    assert not events.feed(stacks_app).watchers


def test_the_panel_stream_refuses_another_origin(stacks_app):
    from api.monitor_api import events_stream
    with stacks_app.test_request_context("/api/v1/events/stream", base_url="https://localhost",
                                         headers={"Origin": "https://evil.example"}):
        g.principal = Principal("eva@HOME", "viewer", "session")
        ws = FakeWs()
        events_stream(ws)
    assert ws.closed[0] == 4403
