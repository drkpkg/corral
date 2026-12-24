"""The backup tests' stack, target and server: a simulated Incus, a real FTP server and the
real restic (ADR 0020)."""

import os
import threading
import time
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from domains.backups import service as backups
from domains.backups.clock import Clock
from domains.backups.models import Backup, ScheduledRun
from domains.operations import runner
from domains.stacks import service as stacks
from infrastructure.database import db
from infrastructure.incus.ownership import COPY_KEY
from tests.domains.backups.engine import Target as MemoryTarget
from tests.domains.stacks.conftest import (  # noqa: F401
    ADMIN,
    MANIFEST,
    OPERATOR,
    VIEWER,
    api,
    apply,
    plan,
    put,
    sim,
    stacks_app,
)
from tests.infrastructure.targets import servers

MARKED = MANIFEST.replace("pgdata: {size: 2GiB}", "pgdata: {size: 2GiB, backup: true}")
NIGHTLY = MARKED + "  backups: {schedule: '0 3 * * *', target: nas}\n"
# Its check starts a temporary copy (domains/backups/verify.py).
VERIFIED = MARKED + ("  backups: {schedule: '0 3 * * *', target: nas, "
                     "verify: {restore: true, acceptUnknownSpool: true}}\n")
DATA = os.urandom(200_000)
URL = "/api/v1/stacks/shop/backups"
MONDAY = datetime(2027, 3, 1, 12, tzinfo=UTC)       # when the stacks of the clock's tests apply
GiB = 2**30


@pytest.fixture
def server(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    running = servers.Ftp(root)
    running.root = root
    yield running
    running.stop()


@pytest.fixture
def target(api, server):  # noqa: F811
    def target(name="nas", encrypted=True, key=True):
        made = api.post("/api/v1/backups/targets", headers=ADMIN, json={
            "name": name, "kind": "ftp", "prefix": name, "encrypted": encrypted,
            "settings": server.settings()})
        assert made.status_code == 201, made.text
        if key:
            api.post("/api/v1/backups/recovery-key", headers=ADMIN)
    return target


@pytest.fixture
def shop(put, plan, apply, sim):  # noqa: F811
    """The stack, applied, with something in its volume. Returns the volume."""
    assert put(MARKED).status_code in (200, 201)
    apply(plan()["id"])
    (volume,) = sim.volumes.values()
    volume["data"] = DATA
    return volume


@pytest.fixture
def take(api):  # noqa: F811
    def take(expect=202, target="nas"):
        response = api.post(URL, json={"target": target}, headers=OPERATOR)
        assert response.status_code == expect, response.text
        return response.get_json()
    return take


@pytest.fixture
def memory(monkeypatch):
    """The backups are kept in memory (engine.py) and not by restic."""
    kept = MemoryTarget()
    monkeypatch.setattr(backups, "repository", kept.engine)
    return kept


@pytest.fixture
def moment(monkeypatch):
    """What time it is for an apply: MONDAY, then that of the last turn."""
    now = {"at": MONDAY}
    monkeypatch.setattr(stacks, "_now", lambda: now["at"])
    return now


@pytest.fixture
def nightly(api, target, put, plan, apply, sim, memory, moment, monkeypatch):  # noqa: F811
    """`shop`, applied, with a backup every night at 03:00 UTC."""
    monkeypatch.setenv("TZ", "UTC")
    target()
    assert put(NIGHTLY).status_code == 201
    assert apply(plan()["id"])["status"] == "completed"
    for volume in sim.volumes.values():
        volume["data"] = DATA


@pytest.fixture
def verified_shop(api, target, put, plan, apply, sim, memory, moment, take,  # noqa: F811
                  monkeypatch):
    """`shop`, applied, whose backups are verified by starting a copy. Returns the id of one."""
    monkeypatch.setenv("TZ", "UTC")
    target()
    assert put(VERIFIED).status_code == 201
    assert apply(plan()["id"])["status"] == "completed"
    for volume in sim.volumes.values():
        volume["data"] = DATA
    return take()["id"]


@pytest.fixture
def copies(sim):  # noqa: F811
    """The names of what is in Incus of any temporary copy."""
    def copies():
        return sorted(key[-1] for held in (sim.instances, sim.volumes)
                      for key, obj in held.items() if COPY_KEY in obj["config"])
    return copies


@pytest.fixture
def follow(api):  # noqa: F811
    """The operation and the ones after it, as the CLI follows them: [(kind, status), ...]."""
    def follow(operation_id):
        found = []
        while operation_id is not None:
            found.append(api.get(f"/api/v1/operations/{operation_id}",
                                 headers=VIEWER).get_json())
            operation_id = found[-1]["next"]
        return found
    return follow


@pytest.fixture
def queued(stacks_app, monkeypatch):  # noqa: F811
    """Jobs wait in one queue instead of running where they are queued. `work(n)` runs the next
    n of them, all of them without a number, one after the other as a worker does, and returns
    the operations it ran."""
    jobs = []

    def enqueue(function, operation_id, *, first=False, **rest):
        jobs.insert(0 if first else len(jobs), (function, operation_id))
    monkeypatch.setattr(runner, "enqueue", enqueue)

    def work(times=100):
        ran = []
        while jobs and len(ran) < times:
            function, operation_id = jobs.pop(0)
            ran.append(operation_id)
            with stacks_app.app_context():
                runner._named(function)(operation_id)
        return ran
    return work


@pytest.fixture
def turn(stacks_app, moment):  # noqa: F811
    """One turn of a clock at that moment."""
    clocks = {}

    def turn(now, clock="one"):
        moment["at"] = now
        with stacks_app.app_context():
            try:
                clocks.setdefault(clock, Clock()).turn(now)
            finally:
                db.session.remove()
    return turn


@pytest.fixture
def runs(stacks_app):  # noqa: F811
    def runs(kind="backup", *fields):
        """(status, due time) of each run, oldest first, or other fields of it."""
        with stacks_app.app_context():
            return [tuple(getattr(run, name) for name in fields or ("status", "due_at"))
                    for run in db.session.execute(db.select(ScheduledRun).filter_by(kind=kind)
                                                  .order_by(ScheduledRun.due_at)).scalars()]
    return runs


@pytest.fixture
def meets(stacks_app):  # noqa: F811
    """`call`, while another transaction has the rows of `lock`. That one goes on with `then`
    and commits once `call` waits for it."""
    def meets(call, lock, then):
        answers = []
        waiting = text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
                       "AND datname = current_database()")
        with stacks_app.app_context(), db.engine.connect() as other, \
                db.engine.connect() as watcher:
            other.execute(lock.with_for_update())
            thread = threading.Thread(target=lambda: answers.append(call()))
            thread.start()
            until = time.monotonic() + 10
            while thread.is_alive() and time.monotonic() < until \
                    and not watcher.execute(waiting).scalar():
                watcher.rollback()          # the view is one snapshot for each transaction
                time.sleep(0.02)
            assert thread.is_alive(), "it did not wait for the other transaction"
            then(other)
            other.commit()
            thread.join(30)
        return answers[0]
    return meets


@pytest.fixture
def change(stacks_app):  # noqa: F811
    """Set columns of a backup's record."""
    def change(backup_id, **values):
        with stacks_app.app_context():
            backup = db.session.get(Backup, backup_id)
            for name, value in values.items():
                setattr(backup, name, value)
            db.session.commit()
    return change
