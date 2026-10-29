"""
The live monitor (PLAN 5.2) against a simulated Incus: rates from two readings, unknown kept
unknown, one sampler for every watcher, and the stream's door.
"""

import json
import time

import pytest
from flask import g

from domains.monitor import sampler as sampling
from shared.auth import Principal
from tests.domains.stacks.conftest import VIEWER

pytestmark = pytest.mark.postgres


@pytest.fixture
def running(sim):
    sim.add_unmanaged("dns")
    sim.add_unmanaged("db")
    sim.add_unmanaged("off", status="Stopped")
    return sim


def test_two_readings_make_rates_and_the_first_has_none(stacks_app, running):
    clock = iter([100.0, 102.0])
    monitor = sampling.Sampler(stacks_app, clock=lambda: next(clock))
    with stacks_app.app_context():
        first, second = monitor.sample(), monitor.sample()
    assert first["status"] == "ok"
    assert first["instances"]["default/dns"]["cpu"] is None          # one reading: no rate
    assert first["members"]["node01"]["instances_cpu"] is None
    dns = second["instances"]["default/dns"]
    assert dns["cpu"] == pytest.approx(0.25)          # 0.5 CPU-seconds in 2 s, live state
    assert dns["rx"] == pytest.approx(500) and dns["tx"] == pytest.approx(250)
    assert dns["memory_used"] == 56 * 2**20 and dns["memory_total"] == 256 * 2**20
    assert dns["disk_root"] == 300 * 2**20
    assert dns["addresses"] == [running.instance("dns")["address"]]
    assert "default/off" not in second["instances"]                 # stopped: no lines
    member = second["members"]["node01"]
    assert member["instances_cpu"] == pytest.approx(0.5)            # dns + db
    assert member["running"] == 2
    assert member["memory_total"] == 16 * 2**30 and member["threads"] == 8
    assert member["network"]["enp5s0"]["rx"] == pytest.approx(1000)  # physical only
    assert set(member["network"]) == {"enp5s0"}
    assert member["pools"]["corral"]["size"] == 214748364800


def test_a_member_that_cannot_be_read_is_unknown_not_zero(stacks_app, running):
    running.metrics_error = "metrics are down"
    monitor = sampling.Sampler(stacks_app)
    with stacks_app.app_context():
        sample = monitor.sample()
    member = sample["members"]["node01"]
    assert member["status"] == "unknown" and "metrics are down" in member["reason"]
    assert "instances_cpu" not in member and sample["instances"] == {}


def test_a_cached_counter_gives_a_rate_between_changes_and_holds_it(stacks_app):
    # /1.0/metrics is cached by Incus for about 8 s: equal readings in between.
    monitor = sampling.Sampler(stacks_app)
    readings = [(0, 100.0), (2, 100.0), (4, 100.0), (8, 900.0), (10, 900.0), (16, 1700.0)]
    rates = [monitor._cached_rate("p/x", "read", value, at) for at, value in readings]
    assert rates == [None, None, None, 100.0, 100.0, 100.0]


def test_cached_disk_io_never_shows_a_zero_then_a_burst(stacks_app, running):
    # The sampler reads /1.0/metrics every METRICS_EVERY ticks, and each reading has changed.
    clock = iter(float(2 * n) for n in range(20))
    monitor = sampling.Sampler(stacks_app, clock=lambda: next(clock))
    with stacks_app.app_context():
        reads = [monitor.sample()["instances"]["default/dns"]["read"] for _ in range(9)]
    assert reads[:4] == [None] * 4                     # no change seen yet
    assert reads[4] == pytest.approx(8000 / 8)          # one change over 8 s
    assert all(r == pytest.approx(1000) for r in reads[4:])


def test_each_tick_reads_the_instances_once_and_the_slow_parts_less_often(stacks_app, running):
    running.members.append({**running.members[0], "server_name": "node02",
                            "url": "https://10.0.0.2:8443"})
    monitor = sampling.Sampler(stacks_app)

    def reads(path, ticks):
        start = len(running.requests)
        with stacks_app.app_context():
            for _ in range(ticks):
                monitor.sample()
        return sum(1 for r in running.requests[start:]
                   if r.method == "GET" and r.url.path == path)

    ticks = sampling.NETWORKS_EVERY
    assert reads("/1.0/instances", ticks) == ticks                  # not once per member
    assert monitor.ticks == ticks
    monitor = sampling.Sampler(stacks_app)
    assert reads("/1.0/metrics", ticks) == 2 * -(-ticks // sampling.METRICS_EVERY)
    monitor = sampling.Sampler(stacks_app)
    assert reads("/1.0/networks", ticks) == 2                       # once a minute per member
    monitor = sampling.Sampler(stacks_app)
    assert reads("/1.0/networks/enp5s0/state", 3) == 2 * 3          # the counters every tick


def test_a_counter_that_goes_back_gives_no_rate():
    assert sampling._rate(5.0, 9.0, 2.0) is None        # the instance restarted
    assert sampling._rate(9.0, 5.0, 2.0) == 2.0
    assert sampling._rate(9.0, None, 2.0) is None


def test_one_sampler_feeds_every_watcher_and_keeps_history(stacks_app, running, monkeypatch):
    monkeypatch.setattr(sampling, "INTERVAL", 0.05)
    monkeypatch.setattr(sampling, "IDLE", 0.2)
    monitor = sampling.Sampler(stacks_app)
    a, history_a = monitor.watch()
    b, _ = monitor.watch()
    assert history_a == []
    first_a, first_b = a.get(timeout=5), b.get(timeout=5)
    assert first_a is first_b                                       # the same reading
    calls = running.metrics_calls
    late, history = monitor.watch()
    assert history and history[-1]["at"] >= first_a["at"]
    for q in (a, b, late):
        monitor.leave(q)
    deadline = time.time() + 5
    while monitor.thread is not None and time.time() < deadline:
        time.sleep(0.05)
    assert monitor.thread is None                                   # stopped when idle
    assert running.metrics_calls >= calls


def test_history_is_bounded(stacks_app):
    monitor = sampling.Sampler(stacks_app)
    for index in range(sampling.HISTORY + 20):
        monitor.publish({"at": index})
    assert len(monitor.history) == sampling.HISTORY and monitor.history[0]["at"] == 20


def test_the_snapshot_needs_a_principal(api, running):
    assert api.get("/api/v1/monitor").status_code == 401
    answer = api.get("/api/v1/monitor", headers=VIEWER).get_json()
    assert answer["interval"] == sampling.INTERVAL and isinstance(answer["samples"], list)


class FakeWs:
    def __init__(self, frames=1):
        self.closed, self.sent, self.frames = None, [], frames

    @property
    def connected(self):
        return self.closed is None and len(self.sent) <= self.frames

    def close(self, reason=None, message=None):
        self.closed = (reason, message)

    def send(self, data):
        self.sent.append(json.loads(data))


@pytest.mark.parametrize("origin,principal,code", [
    ("https://evil.example", Principal("eva@HOME", "viewer", "session"), 4403),
    ("https://localhost", None, 4401),
    ("https://localhost", Principal("root@HOME", "admin", "session"), 4403),
])
def test_the_stream_refuses_before_it_watches(stacks_app, origin, principal, code):
    from api.monitor_api import monitor_stream
    with stacks_app.test_request_context("/api/v1/monitor/stream", base_url="https://localhost",
                                         headers={"Origin": origin}):
        g.principal = principal
        ws = FakeWs()
        monitor_stream(ws)
    assert ws.closed[0] == code


def test_the_stream_sends_history_then_samples(stacks_app, running, monkeypatch):
    from api.monitor_api import monitor_stream
    monkeypatch.setattr(sampling, "INTERVAL", 0.05)
    monkeypatch.setattr(sampling, "IDLE", 0.1)
    with stacks_app.test_request_context("/api/v1/monitor/stream", base_url="https://localhost",
                                         headers={"Origin": "https://localhost"}):
        g.principal = Principal("eva@HOME", "viewer", "session")
        ws = FakeWs(frames=2)
        monitor_stream(ws)
    kinds = [frame["type"] for frame in ws.sent]
    assert kinds[0] == "history" and "sample" in kinds[1:]
    assert ws.sent[-1]["sample"]["status"] == "ok"
    monitor = sampling.sampler(stacks_app)
    assert not monitor.watchers                                     # it left when done


def test_the_sampler_holds_no_transaction_between_readings(stacks_app, running, monkeypatch):
    # It once kept the cluster read's transaction open, and a TRUNCATE waited two minutes.
    import psycopg2

    from tests.conftest import TEST_DATABASE_URL
    monkeypatch.setattr(sampling, "INTERVAL", 0.3)
    monitor = sampling.Sampler(stacks_app)
    watching, _ = monitor.watch()
    watching.get(timeout=5)
    time.sleep(0.1)                     # between two readings
    connection = psycopg2.connect(TEST_DATABASE_URL)
    try:
        with connection.cursor() as cursor:
            cursor.execute("SET lock_timeout = '200ms'")
            cursor.execute("LOCK TABLE cluster IN ACCESS EXCLUSIVE MODE")   # fails if held
        connection.rollback()
    finally:
        connection.close()
        monitor.leave(watching)
        monitor.stop()
