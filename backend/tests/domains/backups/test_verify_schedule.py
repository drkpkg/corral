"""The scheduled check of a stack that asks for `verify.restore` (ADR 0020, "As built: step 5"),
through a clock that is told the time, and what the stack says of it."""

from datetime import UTC, datetime, timedelta

import pytest

from domains.backups import copies as records
from domains.backups import schedule
from domains.backups.models import Verification
from domains.operations.models import Operation
from domains.stacks import actions as stack_actions
from domains.stacks import service as stacks
from infrastructure.database import db
from tests.domains.backups.conftest import MANIFEST, OPERATOR, VERIFIED, VIEWER, GiB
from tests.infrastructure.incus.simulated import IMPORTING

pytestmark = pytest.mark.postgres
TURN = timedelta(seconds=30)
CHECK_AT = datetime(2027, 3, 7, 5, tzinfo=UTC)      # the Sunday after MONDAY (conftest.py)


@pytest.fixture
def checked(verified_shop, turn, stacks_app):
    """Turn the clock to after the week's check. Returns what the check opened."""
    def checked():
        turn(CHECK_AT - timedelta(days=6))
        for turns in range(5):                      # the backup, the prune and the check are due
            turn(CHECK_AT + turns * TURN)
        with stacks_app.app_context():
            return db.session.execute(db.select(Operation.kind, Operation.status).filter(
                Operation.kind.in_(("backup-check", "backup-verify", "verify-clear")))
                .order_by(Operation.id)).tuples().all()
    return checked


@pytest.fixture
def state(stacks_app):
    def state(now=None):
        with stacks_app.app_context():
            return schedule.of_stack(stacks.get_stack("shop"), now)["schedule"]
    return state


@pytest.fixture
def newest(api):
    def newest():
        return api.get("/api/v1/backups", headers=VIEWER).get_json()["backups"][0]
    return newest


def short_of_memory(sim):
    sim.memory = {"total": 2 * GiB, "used": 2 * GiB - 2**20}


def test_the_weeks_check_starts_the_newest_backup(checked, runs, state, newest, copies):
    assert checked() == [("backup-verify", "completed"), ("verify-clear", "completed")]
    assert runs("check")[0] == ("completed", CHECK_AT) and copies() == []
    assert newest()["status"] == "verified"
    shown = state()
    assert shown["verify"] == {"level": "verified", "before_delete": True, "blocked": []}
    assert shown["check"]["last"]["status"] == "completed" and shown["attention"] is None


def test_a_backup_that_cannot_be_started_is_read_back_and_says_why(checked, runs, state, newest,
                                                                   sim):
    short_of_memory(sim)
    assert checked() == [("backup-check", "completed")]
    assert runs("check")[0][0] == "completed"
    last = newest()
    assert last["status"] == "readable" and "memory free" in last["verify_error"]
    attention = state()["attention"]
    assert attention["kind"] == "unverified" and attention["reason"] == last["verify_error"]


def test_a_copy_that_does_not_become_ready_is_what_needs_attention(checked, runs, state, newest,
                                                                   sim, monkeypatch):
    monkeypatch.setattr(stack_actions, "PROBE_INTERVAL", 10_000)        # tried once
    sim.exec_rules = lambda name, command: (1, "") if name.startswith("corral-verify") else None
    assert checked() == [("backup-verify", "failed"), ("verify-clear", "completed")]
    assert runs("check")[0][0] == "failed"
    attention = state()["attention"]
    assert attention["kind"] == "unverified" and "not ready" in attention["reason"]


def test_a_damaged_backup_comes_before_all_that(checked, state, memory):
    memory.spoil = lambda content: content[:-2000] + bytes(1000) + content[-1000:]
    assert checked()[0] == ("backup-verify", "failed")
    assert state()["attention"]["kind"] == "unreadable"


def test_a_copy_that_stays_is_told_after_an_hour(checked, state, sim, stacks_app, api, turn):
    sim.hold.add("Stopping instance")
    # The clock's time is months after the operations' own, so it tries again at once.
    assert checked()[:2] == [("backup-verify", "completed"), ("verify-clear", "unknown")]
    with stacks_app.app_context():
        ended = db.session.execute(db.select(Verification)).scalar_one().finished_at
    assert state(ended + timedelta(minutes=59))["attention"] is None
    attention = state(ended + timedelta(minutes=61))["attention"]
    assert attention["kind"] == "copy-left" and attention["reason"]
    # The clock tries again by itself, and then there is nothing to say.
    sim.hold.clear()
    for held in sim.operations.values():
        held["status"] = "Success"
    turn(ended + records.AGAIN + TURN)
    assert state(ended + timedelta(minutes=61))["attention"] is None
    assert api.get("/api/v1/stacks/shop/backups", headers=VIEWER).get_json()["copy"] is None


@pytest.mark.parametrize("ends", ["deleted", "without backups"])
def test_a_copy_that_outlives_its_stacks_schedule_is_still_told(
        api, checked, sim, copies, stacks_app, put, plan, apply, ends):
    """It may be running, and nobody looks at what a stack that is gone says of itself."""
    def left():
        shown = [api.get(f"/api/v1/{of}", headers=VIEWER).get_json()["copies_left"]
                 for of in ("stacks", "backups")]
        assert shown[0] == shown[1]
        return shown[0]
    sim.hold.add("Stopping instance")
    checked()
    with stacks_app.app_context():
        found = db.session.execute(db.select(Verification)).scalar_one()
        found.finished_at -= timedelta(minutes=61)
        db.session.commit()
    assert copies() != [] and left() == []          # the stack's own schedule says it
    sim.hold.clear()
    if ends == "deleted":
        assert apply(plan(kind="delete", last_backup="none")["id"])["status"] == "completed"
    else:
        assert put(MANIFEST).status_code == 201
        assert apply(plan()["id"])["status"] == "completed"
    (copy,) = left()
    assert (copy["stack"], copy["stack_deleted"]) == ("shop", ends == "deleted")
    assert (copy["status"], copy["member"]) == ("left", "node01")
    assert copy["error"] and copy["operation"]


def test_the_clock_waits_for_a_stack_that_is_being_worked_on(verified_shop, api, turn, sim, copies,
                                                             stacks_app, monkeypatch):
    """What is open there may be what stopped the removal."""
    sim.hold.add(IMPORTING)
    api.post(f"/api/v1/backups/{verified_shop}/verify", json={"accept_unknown_spool": True},
             headers=OPERATOR)
    left = copies()
    assert left
    sim.hold.clear()
    for held in sim.operations.values():
        held["status"] = "Success"
    with stacks_app.app_context():
        found = db.session.execute(db.select(Verification)).scalar_one()
        after = records.last_operation(found).finished_at + records.AGAIN + TURN
        db.session.add(Operation(id=900, stack_id=found.stack_id, kind="apply", status="running",
                                 created_by="t"))
        db.session.commit()
    monkeypatch.setattr("domains.operations.runner.queue_lost", lambda queue: [])
    turn(after)
    assert copies() == left
    with stacks_app.app_context():
        db.session.get(Operation, 900).status = "completed"
        db.session.commit()
    turn(after)
    assert copies() == []


def test_the_stack_says_why_its_backups_could_never_be_started(api, put, plan, apply, target,
                                                               state, sim, moment):
    """And the plan says it before that."""
    target()
    text = VERIFIED.replace("      probes:\n        ready: {exec: [pg_isready, -U, postgres], "
                            "timeout: 5s}\n", "")
    assert text != VERIFIED and put(text).status_code == 201
    planned = plan()
    assert any("cannot be copied in isolation" in n and "pgdata" in n for n in planned["notes"])
    apply(planned["id"])
    (blocked,) = state()["verify"]["blocked"]
    assert "pgdata" in blocked and "ready probe" in blocked
