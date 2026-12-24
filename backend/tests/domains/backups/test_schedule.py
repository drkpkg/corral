"""What the API shows of a stack's schedule (ADR 0020): the runs, the next one, and when a stack
asks for attention. The rows are written by hand."""

from datetime import UTC, datetime, timedelta

import pytest

from domains.backups import schedule
from domains.backups.models import ScheduledRun
from domains.operations.models import Operation
from domains.stacks import service as stacks
from infrastructure.database import db
from tests.domains.backups.conftest import URL
from tests.domains.stacks.conftest import MANIFEST, OPERATOR, VIEWER

pytestmark = [pytest.mark.postgres, pytest.mark.usefixtures("nightly")]
DUE = datetime(2027, 3, 2, 3, tzinfo=UTC)
MINUTE, DAY = timedelta(minutes=1), timedelta(days=1)


@pytest.fixture
def rows(stacks_app):
    """Write runs of `shop`'s backup, and with `check` how its newest check ended."""
    def rows(*runs, check=None):
        with stacks_app.app_context():
            stack = stacks.find_stack("shop").id
            db.session.execute(db.delete(ScheduledRun))         # those of the apply
            for values in runs:
                db.session.add(ScheduledRun(**{"stack_id": stack, "kind": "backup", **values}))
            if check:
                db.session.add(Operation(stack_id=stack, kind="backup-check", status=check,
                                         created_by="test", error=f"it is {check}",
                                         finished_at=DUE))
            db.session.commit()
    return rows


@pytest.fixture
def state(stacks_app):
    def state(now):
        with stacks_app.app_context():
            stack = stacks.find_stack("shop")
            found = schedule.summaries(now)
            assert list(found) == [stack.id]
            # The stack's own page says the same.
            assert schedule.of_stack(stack, now)["schedule"].items() >= found[stack.id].items()
            return found[stack.id]
    return state


def ended(status, reason=None, due=DUE):
    return {"status": status, "due_at": due, "reason": reason, "started_at": due,
            "finished_at": due + MINUTE}


def waiting(due=DUE, **values):
    return {"status": "waiting", "due_at": due, **values}


REFUSED = {"reason": "Volume missing: pgdata", "refused": True}


@pytest.mark.parametrize("runs, check, late, kind, reason", [
    ([], None, DAY, None, None),
    ([ended("completed"), waiting(DUE + DAY)], "completed", DAY, None, None),
    ([ended("failed", "no room")], None, DAY, "failed", "no room"),
    # It did not start at all: the next due time came first.
    ([ended("missed", "An operation is open: 7")], None, DAY, "not-started",
     "An operation is open: 7"),
    # Only the last one counts.
    ([ended("failed", "no room"), ended("completed", due=DUE + DAY)], None, 2 * DAY, None, None),
    # Whatever a clock that was ahead for a while left in the future.
    ([ended("completed", due=DUE + 300 * DAY), ended("failed", "no room", due=DUE + DAY)], None,
     2 * DAY, "failed", "no room"),
    # Refused, and tried a moment ago.
    ([waiting(**REFUSED, tried_at=DUE + 11 * MINUTE)], None, 11 * MINUTE, "not-started",
     "Volume missing: pgdata"),
    ([waiting(**REFUSED, tried_at=DUE + 9 * MINUTE)], None, 9 * MINUTE, None, None),
    # Its turn has not come: the queue is long, and nothing is wrong.
    ([waiting(reason="Operation 7 is running", tried_at=DUE + 59 * MINUTE)], None, 60 * MINUTE,
     None, None),
    # The worker that keeps the schedule is stopped.
    ([waiting()], None, 11 * MINUTE, "not-started", "corral-worker.service"),
    ([waiting(**REFUSED, tried_at=DUE)], None, 11 * MINUTE, "not-started",
     "corral-worker.service"),
    ([ended("completed")], "failed", DAY, "unreadable", "it is failed"),
    ([ended("completed")], "unknown", DAY, "unreadable", "it is unknown"),
    ([ended("completed")], "running", DAY, None, None),
    # The worst one is told.
    ([ended("failed", "no room"), waiting(DUE + DAY, **REFUSED, tried_at=DUE + DAY)], "failed",
     DAY + 11 * MINUTE, "failed", "no room"),
    ([ended("missed", "busy")], "failed", DAY, "not-started", "busy"),
])
def test_when_a_stack_asks_for_attention(rows, state, runs, check, late, kind, reason):
    rows(*runs, check=check)
    found = state(DUE + late)["attention"]
    assert (found and found["kind"]) == kind
    if kind:
        assert reason in found["reason"] and found["at"]


def test_what_runs_and_what_waits(rows, state):
    rows(ended("completed", due=DUE - DAY), waiting(**REFUSED, tried_at=DUE + MINUTE))
    found = state(DUE + MINUTE)
    assert found["waiting"] == {"due_at": DUE.isoformat(), "reason": "Volume missing: pgdata",
                                "refused": True, "operation": None}
    assert found["last"]["due_at"] == (DUE - DAY).isoformat() and found["running"] is None
    assert found["next_at"] == (DUE + DAY).isoformat()
    # Before its time it is only the next one.
    assert state(DUE - MINUTE)["waiting"] is None


def test_the_list_of_stacks_and_the_stacks_page(api, put, turn):
    assert put(MANIFEST.replace("name: shop", "name: plain"), name="plain").status_code == 201
    turn(DUE - MINUTE)
    turn(DUE)
    listed = {s["name"]: s["backups"]
              for s in api.get("/api/v1/stacks", headers=VIEWER).get_json()["stacks"]}
    assert listed["plain"] is None
    shown = listed["shop"]
    assert set(shown) == {"schedule", "target", "time_zone", "next_at", "running", "waiting",
                          "last", "attention"}
    assert (shown["schedule"], shown["target"], shown["time_zone"]) == ("0 3 * * *", "nas", "UTC")

    page = api.get(URL, headers=VIEWER).get_json()
    (backup,) = page["backups"]
    assert shown["last"] == page["runs"][0]
    assert set(shown["last"]) == {"due_at", "status", "reason", "started_at", "finished_at",
                                  "operation", "backup"}
    assert (shown["last"]["status"], shown["last"]["backup"]) == ("completed", backup["id"])
    assert backup["scheduled_for"] == DUE.isoformat() and backup["stack_deleted"] is False
    assert backup["deletable"] is True
    full = page["schedule"]
    assert full.items() >= shown.items()
    assert full["retention"] == {"daily": 7} and full["pre"] == []
    assert full["check"]["schedule"] == "0 5 * * 0" and full["check"]["next_at"]
    assert full["check"]["last"] is None and full["prune"]["next_at"]
    every = api.get("/api/v1/backups", headers=VIEWER).get_json()
    assert every == {"backups": [backup], "time_zone": "UTC", "copies_left": []}


def test_the_page_shows_the_last_runs_and_no_more(rows, api):
    rows(*(ended("completed", due=DUE + day * DAY) for day in range(12)))
    runs = api.get(URL, headers=VIEWER).get_json()["runs"]
    assert [r["due_at"] for r in runs] == [
        (DUE + day * DAY).isoformat() for day in range(11, 1, -1)]


def test_a_run_is_what_its_backup_was(api, turn, memory, runs, change):
    """The run follows from `backup` to `backup-store`, and a backup that is whole counts, even
    when a step after it failed."""
    turn(DUE - MINUTE)
    turn(DUE)
    (first,) = api.get(URL, headers=VIEWER).get_json()["backups"]
    change(first["id"], status="deleting")
    turn(DUE + MINUTE)
    memory.fails = {"snapshots"}
    turn(DUE + DAY)
    backup, old = api.get(URL, headers=VIEWER).get_json()["backups"]
    assert backup["status"] == "stored" and "did not answer" in backup["error"]
    assert old["status"] == "deleting" and "could not be deleted" in old["error"]
    status, reason, operation = runs("backup", "status", "reason", "operation_id")[1]
    assert status == "completed" and reason == backup["error"]
    with api.application.app_context():
        assert db.session.get(Operation, operation).kind == "backup-store"

    memory.fails, memory.down = set(), True
    turn(DUE + DAY + MINUTE)
    turn(DUE + 2 * DAY)
    assert runs("backup", "status")[2] == ("failed",)
    assert "did not answer" in runs("backup", "reason")[2][0]


def test_a_backup_by_hand_ends_no_run(api, turn, runs, take):
    turn(DUE - MINUTE)
    take()
    assert runs("backup", "status") == [("waiting",)]
    backup = api.get(URL, headers=VIEWER).get_json()["backups"][0]
    assert backup["scheduled_for"] is None
    assert api.post(f"/api/v1/backups/{backup['id']}/check", headers=OPERATOR).status_code == 202
    assert runs("check", "status") == [("waiting",)]
