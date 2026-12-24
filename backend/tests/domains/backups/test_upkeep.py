"""Letting go of backups (ADR 0020): retention, the weekly prune and one deleted by hand. The
backups are kept in memory; test_restic.py and test_contract.py have the real ones."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from domains.backups import service, upkeep
from domains.backups.models import Backup, Target
from domains.backups.port import EngineError, Swept, TargetError
from domains.operations import runner
from domains.operations.models import Operation
from domains.stacks import service as stacks
from infrastructure.database import db
from shared.encryption import decrypt
from shared.problem_details import ProblemDetailError
from tests.domains.backups.conftest import DATA, MARKED, NIGHTLY, URL
from tests.domains.backups.engine import MemoryEngine
from tests.domains.stacks.conftest import ADMIN, OPERATOR, VIEWER
from tests.infrastructure.targets import servers

pytestmark = [pytest.mark.postgres, pytest.mark.usefixtures("nightly")]
SUNDAY = datetime(2027, 3, 7, 4, tzinfo=UTC)
DAY, TURN = timedelta(days=1), timedelta(seconds=20)
DUE = SUNDAY - timedelta(hours=1) - 5 * DAY         # Tuesday at 03:00


def every(api):
    """Of deleted stacks too."""
    return api.get("/api/v1/backups", headers=VIEWER).get_json()["backups"]


def listed(api):
    return api.get(URL, headers=VIEWER).get_json()["backups"]


def statuses(api):
    return [(b["scheduled_for"] and b["scheduled_for"][8:10], b["status"]) for b in listed(api)]


def last_operation(app, kind):
    with app.app_context():
        id_ = db.session.execute(db.select(db.func.max(Operation.id)).filter_by(kind=kind)
                                 ).scalar_one()
    return app.test_client().get(f"/api/v1/operations/{id_}", headers=VIEWER).get_json()


@pytest.fixture
def nights(turn):
    """Backups by the schedule, one each night from Tuesday on."""
    def nights(count, first=0):
        turn(DUE + first * DAY - TURN)
        for night in range(first, first + count):
            turn(DUE + night * DAY)
            turn(DUE + night * DAY + TURN)
    return nights


@pytest.fixture
def sweeps(monkeypatch):
    """The target's own files, which no test here looks at."""
    swept = []

    class Place:
        def sweep(self, older_than, timeout):
            assert 0 < timeout <= 1800
            swept.append(older_than)
            return Swept(3, 1)

        def close(self):
            swept.append("closed")
    monkeypatch.setattr(service, "place", lambda target, stack: Place())
    return swept


def daily(put, plan, apply, days, text=NIGHTLY):
    put(text.replace("target: nas}", f"target: nas, retention: {{daily: {days}}}}}"))
    assert apply(plan()["id"])["status"] == "completed"


# -- retention ------------------------------------------------------------------------------------

def test_what_the_policy_no_longer_keeps_goes_with_the_next_backup(api, nights, put, plan, apply,
                                                                    take, memory, stacks_app):
    daily(put, plan, apply, 2)
    nights(1)
    take()                                              # by hand
    nights(3, first=1)
    assert statuses(api) == [("05", "stored"), ("04", "stored"), (None, "stored")]
    assert {b["id"] for b in listed(api)} | {"description", "volume=pgdata"} == memory.kept()
    step = last_operation(stacks_app, "backup-store")["steps"][-1]
    assert step["action"] == "forget-old" and step["detail"] == "1 old backup(s) deleted"
    # restic only forgot them: the space comes back with the weekly prune.
    assert memory.pruned == []


def test_a_backup_on_another_target_lets_nothing_go(api, nights, put, plan, apply, take, target,
                                                    stacks_app):
    target("other")
    nights(3)
    daily(put, plan, apply, 1)
    take(target="other")
    assert "forget-old" not in [
        s["action"] for s in last_operation(stacks_app, "backup-store")["steps"]]
    assert len(listed(api)) == 4


def test_retention_reads_the_policy_when_it_runs(api, nights, put, plan, apply, monkeypatch,
                                                  stacks_app, turn):
    """A long upload can be older than the last apply."""
    nights(2)
    turn(DUE + 2 * DAY - TURN)
    queued = []
    with monkeypatch.context() as patched:
        patched.setattr(runner, "queue", lambda operation: queued.append(operation.id))
        turn(DUE + 2 * DAY)
        with stacks_app.app_context():
            service.run_operation(queued[0])
    put(MARKED)
    apply(plan()["id"])
    with stacks_app.app_context():
        service.run_operation(queued[1])
    assert len(listed(api)) == 3
    assert "keeps no backups on this target" in last_operation(
        stacks_app, "backup-store")["steps"][-1]["detail"]


def test_a_backup_that_cannot_be_forgotten_stays_and_is_not_restored(
        api, nights, put, plan, apply, memory):
    daily(put, plan, apply, 1)
    nights(1)
    memory.fails = {"forget"}
    nights(1, first=1)
    newest, old = listed(api)
    assert newest["status"] == "stored" and "did not answer" in newest["error"]
    assert old["status"] == "deleting" and old["restorable"] is False
    assert "could not be deleted from the target" in old["error"]
    assert old["id"] in memory.kept()                   # its record names what is still there
    refused = api.post(f"/api/v1/backups/{old['id']}/check", headers=OPERATOR)
    assert refused.status_code == 409 and refused.get_json()["title"] == "Not a complete backup"
    refused = api.post("/api/v1/stacks/shop/restore-plans", headers=OPERATOR, json={
        "backup": old["id"], "volumes": {"pgdata": "pgdata"}, "accept_unknown_spool": True})
    assert refused.status_code == 409 and "deleting" in json.dumps(refused.get_json())
    memory.fails = set()
    nights(1, first=2)
    assert statuses(api) == [("04", "stored")] and old["id"] not in memory.kept()


def test_the_error_of_a_backup_that_stays_holds_no_secret(api, nights, put, plan, apply, memory,
                                                          monkeypatch):
    def refuses(self, stored, timeout):
        raise EngineError(f"530 {servers.PASSWORD} is not welcome")
    daily(put, plan, apply, 1)
    nights(1)
    monkeypatch.setattr(MemoryEngine, "forget", refuses)
    nights(1, first=1)
    text = json.dumps(listed(api))
    assert "530 *** is not welcome" in text and servers.PASSWORD not in text


# -- the weekly prune -----------------------------------------------------------------------------

def _snapshot(memory, *tags):
    """In the repository that is there, with these tags."""
    (kept,) = memory.repositories.values()
    id_ = f"by hand {len(memory.tags)}"
    kept[id_], memory.tags[id_] = ("pgdata.tar", b""), tags
    return id_


def test_the_prune_goes_from_what_nobody_needs_to_the_space_it_takes(
        api, nights, turn, memory, sweeps, stacks_app, change):
    nights(2)
    stays, leftover = _snapshot(memory, "laptop"), _snapshot(
        memory, "0b0e8c51-6d6e-4c0c-9a57-1d2f7a3c9e01", "volume=pgdata")
    change(listed(api)[1]["id"], status="deleting")
    turn(SUNDAY - TURN)                                 # Sunday's backup
    turn(SUNDAY)
    operation = last_operation(stacks_app, "backup-prune")
    assert operation["status"] == "completed" and operation["created_by"] == "schedule"
    assert [(s["action"], s["detail"]) for s in operation["steps"]] == [
        ("forget-leftovers", "0 deleted backup(s) and 1 snapshot(s) of no backup forgotten"),
        ("prune-repository", "0 bytes freed"),
        ("sweep-uploads", "3 unfinished upload(s) removed, 1 left: recent, or of unknown age"),
        ("clear-records", "0 record(s) deleted")]
    (kept,) = memory.repositories.values()
    assert stays in kept and leftover not in kept
    assert memory.pruned == [("nas", "shop")] and sweeps == [24 * 3600, "closed"]
    # The backup's own retention had finished with the one that was `deleting`.
    assert statuses(api) == [("07", "stored"), ("03", "stored")]


def test_failed_backups_of_the_schedule_are_forgotten_after_a_month(api, nights, turn, take,
                                                                    memory, sweeps, change):
    nights(1)
    memory.down = True
    take()
    nights(2, first=1)
    memory.down = False
    recent, old, by_hand, whole = listed(api)
    assert [b["status"] for b in (recent, old, by_hand)] == ["failed"] * 3
    before = datetime.now(UTC) - timedelta(days=31)
    for backup in (old, by_hand, whole):
        change(backup["id"], created_at=before)
    turn(SUNDAY - TURN)
    turn(SUNDAY)
    left = {b["id"] for b in listed(api)}
    assert old["id"] not in left and {recent["id"], by_hand["id"], whole["id"]} <= left


def test_every_target_with_backups_is_pruned_and_the_declared_one_first(
        api, nights, turn, take, target, memory, sweeps, stacks_app):
    target("a-first-by-name")
    nights(1)
    take(target="a-first-by-name")
    memory.fails = {"prune"}
    turn(SUNDAY - TURN)
    turn(SUNDAY)
    operation = last_operation(stacks_app, "backup-prune")
    assert [s["target"] for s in operation["steps"]] == ["nas"] * 4 + ["a-first-by-name"] * 4
    assert operation["status"] == "failed" and [s["status"] for s in operation["steps"]] == [
        "succeeded", "failed", *["skipped"] * 6]
    with stacks_app.app_context():
        stack = stacks.get_stack("shop")
        assert service.schedule.of_stack(stack)["schedule"]["prune"]["last"]["status"] == "failed"


def test_the_prune_ends_what_a_delete_began_and_forgets_it_last(api, nights, turn, plan, apply,
                                                                memory, sweeps, stacks_app):
    """No retention runs for a deleted stack. And the prune finds a repository by its records:
    without one, what a failed prune left there would stay for good."""
    nights(1)
    apply(plan(kind="delete", last_backup="none")["id"])
    (backup,) = every(api)
    memory.down = True
    delete(api, backup["id"])
    memory.down, memory.fails = False, {"prune"}
    turn(SUNDAY - TURN)
    turn(SUNDAY)
    (left,) = every(api)
    assert left["status"] == "deleting" and memory.kept() == set() and memory.pruned == []
    memory.fails = set()
    turn(SUNDAY + 7 * DAY - TURN)
    turn(SUNDAY + 7 * DAY)
    assert every(api) == [] and memory.pruned == [("nas", "shop")]
    assert last_operation(stacks_app, "backup-prune")["steps"][-1]["detail"] == (
        "1 record(s) deleted")


def test_a_sweep_the_target_refuses_is_told(api, nights, turn, memory, sweeps, monkeypatch,
                                            stacks_app):
    def refused(target, stack):
        raise TargetError("sweep: 421 too many users")
    nights(1)
    monkeypatch.setattr(service, "place", refused)
    turn(SUNDAY - TURN)
    turn(SUNDAY)
    operation = last_operation(stacks_app, "backup-prune")
    assert operation["status"] == "failed" and "421 too many users" in operation["error"]


def test_there_is_nothing_to_prune_without_backups_nor_beside_another_operation(
        api, take, memory, stacks_app, monkeypatch):
    def refused():
        with stacks_app.app_context(), pytest.raises(ProblemDetailError) as error:
            upkeep.open_prune(service.locked_stack(stacks.get_stack("shop").id), "schedule")
        return error.value
    assert refused().title == "Nothing to clean"
    take()
    monkeypatch.setattr(runner, "queue", lambda operation: None)
    take()                                              # `backup`, which holds the stack
    assert refused().title == "An operation is open" and refused().extra["operation"]
    with stacks_app.app_context():
        db.session.execute(db.update(Operation).filter_by(status="pending").values(
            status="completed"))
        db.session.commit()
    api.post(f"/api/v1/backups/{listed(api)[1]['id']}/check", headers=OPERATOR)
    assert refused().title == "An operation is open"


# -- a repository that is not where it was --------------------------------------------------------

def test_without_its_repository_no_backup_is_forgotten_and_none_is_taken(
        api, nights, turn, put, plan, apply, memory, sweeps, stacks_app):
    """The disk of the FTP server is not mounted: it answers, and has nothing. A new repository
    there would make every older backup look as if it had been forgotten."""
    daily(put, plan, apply, 1)
    nights(1)
    (first,) = listed(api)
    mounted = dict(memory.repositories)
    memory.repositories.clear()
    nights(1, first=1)
    failed, kept = listed(api)
    assert failed["status"] == "failed" and "may not be mounted" in failed["error"]
    assert kept["id"] == first["id"] and kept["status"] == "stored"
    assert memory.repositories == {}
    delete(api, first["id"])
    assert "may not be mounted" in listed(api)[1]["error"]
    turn(SUNDAY - TURN)
    turn(SUNDAY)
    assert last_operation(stacks_app, "backup-prune")["status"] == "failed"
    assert listed(api)[-1]["id"] == first["id"] and listed(api)[-1]["status"] == "deleting"
    memory.repositories.update(mounted)
    delete(api, first["id"])
    assert first["id"] not in {b["id"] for b in listed(api)} | memory.kept()


def test_a_backup_that_never_reached_the_target_can_be_deleted(api, take, memory):
    memory.down = True
    take()
    memory.down = False
    delete(api, listed(api)[0]["id"])
    assert listed(api) == [] and memory.repositories == {}


# -- one by hand ----------------------------------------------------------------------------------

def delete(api, backup, expect=202, headers=ADMIN):
    answer = api.delete(f"/api/v1/backups/{backup}", headers=headers)
    assert answer.status_code == expect, answer.text
    return answer.get_json()


def test_deleting_one_leaves_the_others_and_the_last_one_empties_the_repository(
        api, take, memory, sweeps, stacks_app):
    take()
    take()
    newest, first = listed(api)
    delete(api, first["id"], 403, OPERATOR)
    delete(api, "nope", 404)
    answer = delete(api, first["id"])
    assert answer["id"] == first["id"] and answer["status"] == "deleting"
    assert answer["operation"] and answer["error"] is None and answer["deletable"] is False
    assert [b["id"] for b in listed(api)] == [newest["id"]]
    operation = last_operation(stacks_app, "backup-forget")
    assert [s["action"] for s in operation["steps"]] == ["forget-backup", "drop-record"]
    assert first["id"] not in memory.kept() and memory.pruned == [] and sweeps == []
    delete(api, newest["id"])
    operation = last_operation(stacks_app, "backup-forget")
    assert [s["action"] for s in operation["steps"]] == [
        "forget-backup", "prune-repository", "sweep-uploads", "drop-record"]
    assert memory.kept() == set() and memory.pruned == [("nas", "shop")]
    assert sweeps == [0, "closed"]                      # nothing is being sent there
    delete(api, newest["id"], 404)
    assert api.get("/api/v1/activity", headers=VIEWER).status_code == 200


@pytest.mark.parametrize("tag", ["volume=pgdata", "description"])
def test_what_a_step_stored_twice_goes_with_the_backup(api, take, memory, tag):
    """The step was killed after restic had stored it, and was run again. The record names the
    second one."""
    take()
    take()
    first = listed(api)[1]["id"]
    _snapshot(memory, first, tag)
    delete(api, first)
    assert first not in memory.kept() and len(memory.kept()) == 3


@pytest.mark.parametrize("by", ["an admin", "the weekly prune"])
def test_the_error_of_a_deletion_holds_no_secret(api, nights, turn, take, sweeps, memory,
                                                 monkeypatch, stacks_app, by):
    with stacks_app.app_context():
        shop = stacks.get_stack("shop").id
        password = stacks.secret_values(shop)["db-password"]
        key = decrypt(service.recovery_key_row().key_encrypted)

    def refuses(self, timeout):
        raise EngineError(f"530 {servers.PASSWORD} is not welcome, nor {password}, nor {key}")
    nights(1)
    monkeypatch.setattr(MemoryEngine, "snapshots", refuses)
    if by == "an admin":
        delete(api, listed(api)[0]["id"])
        kind = "backup-forget"
        assert "530 *** is not welcome, nor ***, nor ***" in listed(api)[0]["error"]
    else:
        turn(SUNDAY - TURN)
        turn(SUNDAY)
        kind = "backup-prune"
    operation = last_operation(stacks_app, kind)
    assert "530 *** is not welcome, nor ***, nor ***" in operation["error"]
    text = json.dumps([operation, listed(api)])
    assert not [value for value in (servers.PASSWORD, password, key) if value in text]


def test_one_that_could_not_be_deleted_can_be_deleted_again(api, take, memory):
    take()
    (backup,) = listed(api)
    memory.down = True
    delete(api, backup["id"])
    (left,) = listed(api)
    assert left["status"] == "deleting" and "did not answer" in left["error"]
    assert left["deletable"] is True
    memory.down = False
    assert delete(api, backup["id"])["error"] is None
    assert listed(api) == []


def test_a_deleted_stacks_backup_can_be_deleted(api, nights, plan, apply, memory):
    nights(1)
    apply(plan(kind="delete", last_backup="none")["id"])
    (backup,) = api.get("/api/v1/backups", headers=VIEWER).get_json()["backups"]
    assert backup["stack_deleted"] is True and backup["deletable"] is True
    delete(api, backup["id"])
    assert memory.kept() == set()
    assert api.get("/api/v1/backups", headers=VIEWER).get_json()["backups"] == []


def _end_all(stacks_app):
    with stacks_app.app_context():
        db.session.execute(db.update(Operation).values(status="completed"))
        db.session.commit()


def test_nothing_is_deleted_beside_another_operation(api, take, plan, apply, target,
                                                     monkeypatch, stacks_app):
    take()
    target("other")
    (backup,) = listed(api)
    monkeypatch.setattr(runner, "queue", lambda operation: None)
    api.post(f"/api/v1/backups/{backup['id']}/check", headers=OPERATOR)
    refused = delete(api, backup["id"], 409)
    assert refused["title"] == "An operation is open" and refused["operation"]
    assert listed(api)[0]["status"] == "stored" and listed(api)[0]["deletable"] is False
    _end_all(stacks_app)
    # And one that holds the stack: the backup that is being taken is its own.
    taking = take()
    assert delete(api, taking["id"], 409)["title"] == "An operation is open"
    assert delete(api, backup["id"], 409)["title"] == "An operation is open"
    assert [b["status"] for b in listed(api)] == ["running", "stored"]
    _end_all(stacks_app)
    delete(api, backup["id"])
    # The target stays while a deletion works on it, and one with nothing of the stack does not.
    assert api.delete("/api/v1/backups/targets/nas", headers=ADMIN).status_code == 409
    assert api.delete("/api/v1/backups/targets/other", headers=ADMIN).status_code == 204
    # It holds nothing of the stack.
    assert apply(plan()["id"])["id"]


def test_a_target_stays_while_a_prune_works_on_it(api, take, target, monkeypatch, stacks_app):
    take()
    target("other")
    monkeypatch.setattr(runner, "queue", lambda operation: None)
    with stacks_app.app_context():
        upkeep.open_prune(service.locked_stack(stacks.get_stack("shop").id), "schedule")
        db.session.commit()
    refused = api.delete("/api/v1/backups/targets/nas", headers=ADMIN)
    assert refused.status_code == 409 and refused.get_json()["title"] == "The target is in use"
    assert api.delete("/api/v1/backups/targets/other", headers=ADMIN).status_code == 204


def test_a_target_says_which_stacks_use_it(api, target):
    target("other")
    shown = {t["name"]: t["used_by"] for t in
             api.get("/api/v1/backups/targets", headers=VIEWER).get_json()["targets"]}
    assert shown == {"nas": ["shop"], "other": []}


# -- a job that is queued twice -------------------------------------------------------------------

def test_a_job_queued_again_after_its_operation_ended_does_nothing(api, sim, memory, take,
                                                                    stacks_app):
    """A failed backup removes its copies when it ends. By then they may be a later one's."""
    memory.down = True
    take()
    failed = last_operation(stacks_app, "backup-store")["id"]
    (volume,) = sim.volumes.values()
    sim.volumes[("default", "corral", "of-a-later-one")] = {
        **volume, "config": {**volume["config"], "user.corral.backup": listed(api)[0]["id"]}}
    with stacks_app.app_context():
        assert service.run_operation(failed) == "failed"
        assert db.session.execute(db.select(Backup.status)).scalar_one() == "failed"
    assert len(sim.volumes) == 2 and volume["data"] == DATA
    delete(api, listed(api)[0]["id"])
    memory.down = False
    with stacks_app.app_context():
        done = db.session.execute(db.select(db.func.max(Operation.id))).scalar_one()
        assert upkeep.run_operation(done) == "failed"
        assert db.session.execute(db.select(Target.name)).scalar_one() == "nas"
    assert listed(api)[0]["status"] == "deleting"
