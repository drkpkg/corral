"""The clock of the schedule (ADR 0020), a turn at a time and at the moment each test says. The
backups are kept in memory and the jobs run inside the turn that queues them."""

from datetime import UTC, datetime, timedelta

import pytest
from rq import Queue
from sqlalchemy import event

from domains.backups import clock, due
from domains.backups.models import RecoveryKey, ScheduledRun
from domains.operations import runner
from domains.operations.models import Operation
from domains.stacks.models import Stack
from infrastructure.database import db
from infrastructure.queue import INLINE, LONG, OPERATIONS, connection
from shared import cron
from tests.domains.backups.conftest import DATA, MARKED, MONDAY, NIGHTLY, URL
from tests.domains.stacks.conftest import ADMIN, OPERATOR, VIEWER

pytestmark = [pytest.mark.postgres, pytest.mark.usefixtures("nightly")]
DUE = datetime(2027, 3, 2, 3, tzinfo=UTC)
DAY, TURN = timedelta(days=1), timedelta(seconds=clock.TURN)
SUNDAY = datetime(2027, 3, 7, tzinfo=UTC)


@pytest.fixture
def logged(monkeypatch, caplog):
    """What the clock logged. The migrations of the test database disable its logger."""
    monkeypatch.setattr(clock.log, "disabled", False)
    return caplog


def taken(api):
    """(when it was due, status) of each backup, newest first."""
    return [(b["scheduled_for"], b["status"])
            for b in api.get(URL, headers=VIEWER).get_json()["backups"]]


@pytest.fixture
def forget_runs(stacks_app):
    def forget_runs():
        with stacks_app.app_context():
            db.session.execute(db.delete(ScheduledRun))
            db.session.commit()
    return forget_runs


@pytest.fixture
def unqueued(monkeypatch):
    """Operations are opened and no worker takes them, until `unqueued()`."""
    patched = pytest.MonkeyPatch()
    patched.setattr(runner, "queue", lambda operation: None)
    yield patched.undo
    patched.undo()


def test_a_due_time_is_run_once_whatever_the_turns_and_the_clocks(api, turn, runs):
    turn(MONDAY)
    assert runs() == [("waiting", DUE)] and taken(api) == []
    for name in ("one", "two", "one"):
        turn(DUE + TURN, clock=name)
    assert taken(api) == [(DUE.isoformat(), "stored")]
    assert runs() == [("completed", DUE), ("waiting", DUE + DAY)]
    (backup,) = api.get(URL, headers=VIEWER).get_json()["backups"]
    assert backup["created_by"] == "schedule"


def test_a_host_clock_that_goes_back_runs_nothing_again(api, turn, runs, logged):
    turn(MONDAY)
    turn(DUE + TURN)
    turn(DUE + 2 * TURN)
    for moment in (DUE - TURN, DUE - TURN / 2, DUE, DUE + TURN):
        turn(moment)
    assert len(taken(api)) == 1 and not logged.records
    assert runs() == [("completed", DUE), ("waiting", DUE + DAY)]


def test_a_host_clock_that_was_ahead_leaves_nothing_behind(api, turn, runs, stacks_app):
    """What it refused then was another due time."""
    turn(MONDAY)
    _downloaded(stacks_app, None)
    turn(DUE + 300 * DAY)
    assert runs("backup", "refused", "tried_at") == [(True, DUE + 300 * DAY)]
    turn(MONDAY + TURN)
    assert runs("backup", "due_at", "refused", "tried_at", "reason") == [
        (DUE, False, None, None)]
    _downloaded(stacks_app, MONDAY)
    turn(DUE)
    assert taken(api) == [(DUE.isoformat(), "stored")]


def test_a_copy_that_cannot_be_looked_at_does_not_stop_the_schedule(api, turn, runs, monkeypatch,
                                                                    logged):
    def breaks(now, principal):
        raise RuntimeError("a bug")
    monkeypatch.setattr(clock.verify, "clear_left", breaks)
    turn(MONDAY)
    turn(DUE + TURN)
    assert runs()[0] == ("completed", DUE) and len(taken(api)) == 1
    assert "a temporary copy that was left could not be looked at" in logged.text


def test_a_row_that_another_clock_holds_is_left_to_it(turn, runs, stacks_app, logged):
    """It may be starting it at this moment: neither its due time nor its state is this one's
    to change."""
    def impatient(connection, *_):
        with connection.cursor() as cursor:
            cursor.execute("SET lock_timeout = '2s'")
    turn(MONDAY)
    with stacks_app.app_context():
        with db.engine.connect() as other:
            other.execute(db.select(ScheduledRun.id).with_for_update())
            event.listen(db.engine, "checkout", impatient)
            turn(DUE + TURN)
            turn(DUE + DAY + TURN)
            event.remove(db.engine, "checkout", impatient)
    assert runs() == [("waiting", DUE)] and not logged.records
    turn(DUE + TURN)
    assert runs() == [("completed", DUE)]


def test_after_a_stop_only_the_last_due_time_is_made_up(api, turn, runs):
    turn(MONDAY)
    turn(DUE + 3 * DAY + timedelta(hours=6))
    assert taken(api) == [((DUE + 3 * DAY).isoformat(), "stored")]
    assert runs() == [("completed", DUE + 3 * DAY)]


def test_a_backup_waits_for_the_stacks_open_operation(api, turn, runs, plan, apply, unqueued,
                                                       stacks_app):
    turn(MONDAY)
    opened = apply(plan()["id"])["id"]
    turn(DUE)
    (waiting,) = runs("backup", "status", "due_at", "refused", "operation_id", "reason")
    assert waiting[:4] == ("waiting", DUE, False, opened)
    assert waiting[4].startswith("An operation is open")
    with stacks_app.app_context():
        assert db.session.execute(db.select(db.func.count(Operation.id))
                                  .filter_by(kind="backup")).scalar_one() == 0
    unqueued()
    with stacks_app.app_context():
        runner.resume_abandoned(("operations",))
    turn(DUE + TURN)
    assert taken(api) == [(DUE.isoformat(), "stored")]
    assert runs("backup", "status", "reason", "refused")[0] == ("completed", None, False)


def test_a_backup_waits_for_an_apply_that_is_being_accepted(turn, runs, meets, stacks_app):
    """Both hold the stack's row while they look for an open operation and add their own."""
    turn(MONDAY)
    with stacks_app.app_context():
        shop = db.session.execute(db.select(Stack.id)).scalar_one()
    meets(lambda: turn(DUE), db.select(Stack.id).filter_by(id=shop), lambda other: other.execute(
        db.insert(Operation).values(stack_id=shop, kind="apply", created_by="ana")))
    ((status, reason),) = runs("backup", "status", "reason")
    assert status == "waiting" and reason.startswith("An operation is open")


def _another_stack(api, put, plan, apply, sim):
    put(MARKED.replace("name: shop", "name: other"), name="other")
    apply(plan("other")["id"])
    for volume in sim.volumes.values():
        volume["data"] = DATA


def test_nothing_is_opened_while_the_long_queue_is_busy(api, turn, runs, put, plan, apply, sim,
                                                         unqueued, stacks_app):
    """An operation that waits in the queue would hold its stack against an apply for hours."""
    turn(MONDAY)
    unqueued()
    _another_stack(api, put, plan, apply, sim)
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(runner, "queue", lambda operation: None)
        made = api.post("/api/v1/stacks/other/backups", json={"target": "nas"},
                        headers=OPERATOR).get_json()
        turn(DUE)
        ((status, refused, busy, reason),) = runs("backup", "status", "refused", "operation_id",
                                                  "reason")
        assert (status, refused) == ("waiting", False) and taken(api) == []
        assert reason == (f"Operation {busy} (backup of other) is pending, and one runs at a "
                          f"time.") and made["status"] == "running"
        apply(plan()["id"])                 # the stack is free
    with stacks_app.app_context():
        runner.resume_abandoned(("operations", "long"))
    turn(DUE + TURN)
    assert taken(api) == [(DUE.isoformat(), "stored")]


def test_one_still_blocked_at_the_next_due_time_was_missed(api, turn, runs, plan, apply,
                                                            unqueued, stacks_app):
    turn(MONDAY)
    apply(plan()["id"])
    turn(DUE)
    turn(DUE + DAY)
    missed, waiting = runs("backup", "status", "due_at", "reason", "finished_at")
    assert missed[:2] == ("missed", DUE) and missed[2].startswith("An operation is open")
    assert missed[3] == DUE + DAY and waiting[:2] == ("waiting", DUE + DAY)
    unqueued()
    with stacks_app.app_context():
        runner.resume_abandoned(("operations",))
    turn(DUE + DAY + TURN)
    assert taken(api) == [((DUE + DAY).isoformat(), "stored")]
    (last,) = api.get(URL, headers=VIEWER).get_json()["runs"][1:]
    assert last["status"] == "missed" and last["backup"] is None


def _downloaded(stacks_app, value):
    with stacks_app.app_context():
        db.session.execute(db.update(RecoveryKey).values(downloaded_at=value))
        db.session.commit()


def test_a_refused_one_is_tried_again_each_minute(api, turn, runs, stacks_app):
    turn(MONDAY)
    _downloaded(stacks_app, None)
    turn(DUE)
    ((status, refused, operation, reason),) = runs("backup", "status", "refused", "operation_id",
                                                   "reason")
    assert (status, refused, operation) == ("waiting", True, None)
    assert reason.startswith("Recovery key not downloaded: ")
    _downloaded(stacks_app, DUE)
    turn(DUE + 2 * TURN)
    assert runs("backup", "status", "tried_at") == [("waiting", DUE)]
    turn(DUE + 3 * TURN)
    assert taken(api) == [(DUE.isoformat(), "stored")]


def test_one_that_was_refused_is_tried_before_what_came_due_after_it(
        api, turn, runs, put, plan, apply, sim, stacks_app, monkeypatch):
    """While the queue is busy nothing is tried, and that is no reason to wait again."""
    put(NIGHTLY.replace("name: shop", "name: zeta").replace("'0 3 * * *'", "'0,1 3 * * *'"),
        name="zeta")
    apply(plan("zeta")["id"])
    for volume in sim.volumes.values():
        volume["data"] = DATA
    turn(MONDAY)
    volumes = dict(sim.volumes)
    sim.volumes = {key: value for key, value in volumes.items() if "shop" not in key[2]}
    with monkeypatch.context() as patched:
        patched.setattr(runner, "queue", lambda operation: None)
        turn(DUE)                               # `shop` is refused, and `zeta` starts
        sim.volumes = volumes
        turn(DUE + TURN)
        turn(DUE + 3 * TURN)
        turn(DUE + 4 * TURN)
    with stacks_app.app_context():
        runner.resume_abandoned(("long",))
    turn(DUE + 4 * TURN + timedelta(seconds=10))
    assert taken(api) == [(DUE.isoformat(), "stored")]
    assert ("waiting", DUE + timedelta(minutes=1)) in runs()        # that one is `zeta`'s


def test_what_refuses_one_is_still_told_while_the_queue_is_busy(api, turn, runs, put, plan,
                                                                 apply, sim, stacks_app,
                                                                 monkeypatch):
    _another_stack(api, put, plan, apply, sim)
    turn(MONDAY)
    _downloaded(stacks_app, None)
    turn(DUE)
    _downloaded(stacks_app, DUE)
    monkeypatch.setattr(runner, "queue", lambda operation: None)
    api.post("/api/v1/stacks/other/backups", json={"target": "nas"}, headers=OPERATOR)
    turn(DUE + 3 * TURN)
    ((refused, reason, tried),) = runs("backup", "refused", "reason", "tried_at")
    assert refused is True and reason.startswith("Recovery key") and tried == DUE + 3 * TURN


def test_a_refused_one_does_not_keep_the_others_from_starting(api, turn, runs, put, plan, apply,
                                                               sim, stacks_app):
    """`shop` is tried first: both are due at once, and its row is the older."""
    put(NIGHTLY.replace("name: shop", "name: zeta"), name="zeta")
    apply(plan("zeta")["id"])
    for volume in sim.volumes.values():
        volume["data"] = DATA
    turn(MONDAY)
    sim.volumes = {key: value for key, value in sim.volumes.items() if "shop" not in key[2]}
    turn(DUE)
    assert taken(api) == []
    (other,) = api.get("/api/v1/stacks/zeta/backups", headers=VIEWER).get_json()["backups"]
    assert other["status"] == "stored"
    assert sorted(runs("backup", "refused", "status")) == [(False, "completed"),
                                                           (True, "waiting")]
    assert any("Volume missing" in (r[0] or "") for r in runs("backup", "reason"))


def test_what_breaks_in_starting_one_is_told_and_tried_again(api, turn, runs, monkeypatch):
    turn(MONDAY)
    with monkeypatch.context() as patched:
        patched.setattr(clock.backups, "open_backup", lambda *a, **k: 1 / 0)
        turn(DUE)
    assert runs("backup", "status", "refused", "reason") == [
        ("waiting", True, "internal error (ZeroDivisionError); see the worker's log")]
    turn(DUE + 3 * TURN)
    assert taken(api) == [(DUE.isoformat(), "stored")]


@pytest.mark.parametrize("then", ["one", "two"], ids=["the same clock", "a new clock"])
def test_an_operation_that_never_reached_the_queue_is_queued(api, turn, runs, monkeypatch, then):
    """The clock died after the commit, or Redis did not answer."""
    def lost(operation):
        raise ConnectionError("redis")
    turn(MONDAY)
    with monkeypatch.context() as patched:
        patched.setattr(runner, "queue", lost)
        with pytest.raises(ConnectionError):
            turn(DUE)
    assert runs() == [("running", DUE)] and taken(api) == [(DUE.isoformat(), "running")]
    turn(DUE + TURN, clock=then)
    assert runs()[0] == ("completed", DUE) and taken(api) == [(DUE.isoformat(), "stored")]


def test_an_operation_that_nobody_will_run_does_not_stop_the_schedule(
        api, turn, runs, put, plan, apply, sim, memory, stacks_app):
    """Redis did not answer as `other`'s backup went on to its second operation. No job names
    it, its worker lives on, and nothing starts while it is open."""
    _another_stack(api, put, plan, apply, sim)
    turn(MONDAY)
    queue, asked = runner.queue, []

    def lost(operation):
        asked.append(operation.kind)
        if operation.kind == "backup-store":
            raise ConnectionError("redis")
        queue(operation)
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(runner, "queue", lost)
        api.post("/api/v1/stacks/other/backups", json={"target": "nas"}, headers=OPERATOR)
    assert asked == ["backup", "backup-store"]
    turn(DUE)
    (other,) = api.get("/api/v1/stacks/other/backups", headers=VIEWER).get_json()["backups"]
    assert other["status"] == "stored" and taken(api) == [(DUE.isoformat(), "stored")]


def test_only_what_no_worker_has_is_queued_again(api, turn, stacks_app, monkeypatch):
    """Its job may be waiting in Redis, or a worker may be running it."""
    monkeypatch.setitem(stacks_app.extensions, INLINE, False)
    opened = api.post(URL, json={"target": "nas"}, headers=OPERATOR).get_json()["operation"]
    with stacks_app.app_context():
        jobs = Queue(LONG, connection=connection())
        try:
            assert len(jobs) == 1 and runner.queue_lost(LONG) == []
            jobs.empty()
            with runner.held(opened):
                assert runner.queue_lost(LONG) == []
            # The worker died with it, or the database went away as a step ended.
            db.session.get(Operation, opened).status = "running"
            db.session.commit()
            assert runner.queue_lost(LONG) == [opened] and len(jobs) == 1
            assert runner.queue_lost(LONG) == []
            assert runner.queue_lost(OPERATIONS) == []
        finally:
            jobs.empty()


def test_a_new_schedule_moves_what_waits(turn, runs, put, plan, apply):
    turn(MONDAY)
    put(NIGHTLY.replace("0 3 * * *", "30 20 * * *"))
    apply(plan()["id"])
    turn(MONDAY + TURN)
    assert runs() == [("waiting", datetime(2027, 3, 1, 20, 30, tzinfo=UTC))]


def test_the_hosts_time_zone_moves_what_waits(turn, runs, monkeypatch):
    turn(MONDAY)
    monkeypatch.setenv("TZ", "America/La_Paz")
    turn(MONDAY + TURN)
    assert runs() == [("waiting", DUE + timedelta(hours=4))]


def test_without_backups_in_the_manifest_only_the_prune_goes_on(api, turn, runs, put, plan,
                                                                 apply):
    turn(MONDAY)
    turn(DUE)
    put(MARKED)
    apply(plan()["id"])
    turn(DUE + TURN)
    assert [status for status, _ in runs()] == ["completed"] and runs("check") == []
    assert runs("prune") == [("waiting", SUNDAY + timedelta(hours=4))]


def test_a_deleted_stacks_backups_are_still_pruned(api, turn, runs, plan, apply, memory):
    turn(MONDAY)
    turn(DUE)
    apply(plan(kind="delete")["id"])
    turn(DUE + TURN)
    turn(SUNDAY + timedelta(hours=5))
    assert runs("check") == [] and [status for status, _ in runs()] == ["completed"]
    assert runs("prune") == [("completed", SUNDAY + timedelta(hours=4))]
    assert memory.pruned == [("nas", "shop")]


def _opened(app):
    """The operations that the schedule opened, in order."""
    with app.app_context():
        return db.session.execute(db.select(Operation.kind).filter_by(created_by="schedule")
                                  .order_by(Operation.id)).scalars().all()


def test_of_what_is_due_at_once_the_backup_is_first_and_the_check_last(turn, runs, put, plan,
                                                                        apply, stacks_app):
    """The prune has to be done before the check: a check reads what the prune left."""
    put(NIGHTLY.replace("0 3 * * *", "0 4 * * *").replace(
        "target: nas}", "target: nas, verify: {schedule: '0 4 * * 0'}}"))
    apply(plan()["id"])
    turn(SUNDAY - DAY)
    turn(SUNDAY - 2 * TURN)                 # Saturday's
    turn(SUNDAY - TURN)
    for turns in range(4):
        turn(SUNDAY + timedelta(hours=4) + turns * TURN)
    assert _opened(stacks_app)[2:] == ["backup", "backup-store", "backup-prune", "backup-check"]


def test_a_sunday_that_was_missed_is_made_up_in_order(api, turn, runs, memory, stacks_app):
    turn(MONDAY)
    turn(DUE)
    turn(SUNDAY - TURN)
    for turns in range(3):
        turn(SUNDAY + timedelta(hours=9) + turns * TURN)
    assert _opened(stacks_app) == ["backup", "backup-store", "backup", "backup-store",
                                   "backup-prune", "backup-check"]
    newest = api.get(URL, headers=VIEWER).get_json()["backups"][0]
    assert newest["scheduled_for"] == (SUNDAY + timedelta(hours=3)).isoformat()
    assert newest["status"] == "readable"
    assert runs("check")[0] == ("completed", SUNDAY + timedelta(hours=5))


def test_a_check_reads_the_newest_that_is_to_be_kept(api, turn, memory, change):
    turn(MONDAY)
    turn(DUE)
    turn(SUNDAY - TURN)
    turn(SUNDAY + timedelta(hours=4))
    newest, older = api.get(URL, headers=VIEWER).get_json()["backups"]
    change(newest["id"], status="deleting")
    memory.fails = {"forget"}                   # and the prune cannot end that
    turn(SUNDAY + timedelta(hours=5))
    turn(SUNDAY + timedelta(hours=5) + TURN)
    assert [status for _, status in taken(api)] == ["deleting", "readable"]


def test_a_stack_that_changed_since_the_turn_began_starts_nothing(api, turn, runs, put, plan,
                                                                  apply, monkeypatch):
    turn(MONDAY)
    wanted = clock._wanted
    with monkeypatch.context() as patched:
        def before():
            found = wanted()
            put(MARKED)
            apply(plan()["id"])
            return found
        patched.setattr(clock, "_wanted", before)
        # The clock has the run's row by then, and an apply leaves that one alone.
        patched.setattr(due, "record", lambda *_: None)
        turn(DUE)
    assert taken(api) == []
    assert runs("backup", "reason") == [("Nothing is scheduled: The stack changed.",)]
    turn(DUE + TURN)
    assert runs() == []


# -- the rows an apply writes itself ---------------------------------------------------------------

def test_a_schedule_is_in_force_from_the_apply(api, turn, runs):
    """The worker that keeps the clock stopped before any turn, over the due time (lab,
    2026-12-23)."""
    assert runs() == [("waiting", DUE)]
    assert runs("check") == [("waiting", SUNDAY + timedelta(hours=5))]
    turn(DUE + 5 * TURN)
    assert taken(api) == [(DUE.isoformat(), "stored")]


def test_an_apply_moves_and_drops_the_rows_of_its_schedule(runs, put, plan, apply):
    put(NIGHTLY.replace("0 3 * * *", "0 13 * * *"))
    apply(plan()["id"])
    assert runs() == [("waiting", datetime(2027, 3, 1, 13, tzinfo=UTC))]
    put(MARKED)
    apply(plan()["id"])
    assert runs() == [] and runs("check") == []


def test_an_apply_ends_well_when_its_schedule_cannot_be_written(runs, put, plan, apply, monkeypatch,
                                                                turn, api):
    put(NIGHTLY.replace("0 3 * * *", "0 13 * * *"))
    with monkeypatch.context() as patched:
        patched.setattr(cron, "next_after", lambda *_: 1 / 0)
        operation = apply(plan()["id"])
    assert operation["status"] == "completed"
    assert api.get("/api/v1/stacks/shop", headers=VIEWER).get_json()["applied_revision"] == 2
    assert runs() == [("waiting", DUE)]         # as it was; the clock's next turn moves it
    turn(MONDAY)
    assert runs() == [("waiting", datetime(2027, 3, 1, 13, tzinfo=UTC))]


def test_a_check_with_no_backup_yet_says_so(api, turn, runs, memory):
    memory.down = True
    turn(SUNDAY + timedelta(hours=9))
    turn(SUNDAY + timedelta(hours=9) + TURN)
    ((status, refused, reason),) = runs("check", "status", "refused", "reason")
    assert (status, refused) == ("waiting", True) and reason.startswith("Nothing to check")


def test_the_runs_of_a_kind_are_not_kept_for_ever(turn, runs, monkeypatch):
    monkeypatch.setattr(due, "_REMEMBERED", 2)
    turn(MONDAY)
    for day in range(4):
        turn(DUE + day * DAY)
        turn(DUE + day * DAY + TURN)
    assert [status for status, _ in runs()] == ["completed", "completed", "waiting"]


def test_a_stack_whose_row_fails_does_not_stop_the_others(turn, runs, put, plan, apply,
                                                          monkeypatch, logged, forget_runs):
    put(NIGHTLY.replace("name: shop", "name: other").replace("0 3 * * *", "0 2 * * *"),
        name="other")
    apply(plan("other")["id"])
    forget_runs()
    whole = cron.next_after

    def broken(expression, moment, zone):
        if expression == "0 2 * * *":
            raise ValueError("broken")
        return whole(expression, moment, zone)
    monkeypatch.setattr(cron, "next_after", broken)
    turn(MONDAY)
    assert runs() == [("waiting", DUE)] and "could not be set" in logged.text


def test_only_an_admin_can_delete_and_the_run_loses_its_backup(api, turn, runs):
    turn(MONDAY)
    turn(DUE)
    (backup,) = api.get(URL, headers=VIEWER).get_json()["backups"]
    assert api.delete(f"/api/v1/backups/{backup['id']}", headers=OPERATOR).status_code == 403
    assert api.delete(f"/api/v1/backups/{backup['id']}", headers=ADMIN).status_code == 202
    (run,) = api.get(URL, headers=VIEWER).get_json()["runs"]
    assert run["status"] == "completed" and run["backup"] is None and run["operation"]
