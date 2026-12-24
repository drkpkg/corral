"""Deleting a stack that declares backups (ADR 0020, "Delete" and "As built: step 5"): it gets a
last backup, which reaches the level that was asked for before anything is destroyed. The backups
are kept in memory; what a check or a copy finds is test_upkeep.py's and test_verify.py's."""

import dataclasses
from datetime import timedelta

import pytest

from domains.backups import verify
from domains.backups.models import Backup, Restore
from domains.backups.port import EngineError
from domains.operations import dispatcher, runner
from domains.operations.models import Operation
from domains.stacks import deletion, planner
from domains.stacks import service as stacks
from domains.stacks.models import Plan, Stack, StackDeletion
from infrastructure.database import db
from infrastructure.incus import IncusUnreachable
from infrastructure.incus.ownership import STACK_KEY
from tests.domains.backups.conftest import (
    ADMIN,
    MONDAY,
    NIGHTLY,
    OPERATOR,
    URL,
    VIEWER,
    GiB,
)
from tests.infrastructure.incus.simulated import IMPORTING

pytestmark = pytest.mark.postgres
READABLE = ["backup", "backup-store", "backup-check", "delete"]
BOTH = ("operations", "long")
PLANS = "/api/v1/stacks/shop/plans"


@pytest.fixture
def stack(api):
    def stack():
        return api.get("/api/v1/stacks/shop", headers=VIEWER).get_json()
    return stack


@pytest.fixture
def delete(plan, apply, follow):
    """Plan it, apply it, and follow every operation of it."""
    def delete(**body):
        planned = plan(kind="delete", **body)
        return follow(apply(planned["id"])["id"])
    return delete


@pytest.fixture
def newest(api):
    def newest():
        return api.get("/api/v1/backups", headers=VIEWER).get_json()["backups"][0]
    return newest


@pytest.fixture
def untouched(sim, stack):
    """Nothing of the stack was destroyed or stopped, and it is what it was."""
    def untouched():
        names = {n for _, n in sim.instances} | {key[-1] for key in sim.volumes}
        assert {"shop-db", "shop-web", "shop-pgdata"} <= names
        assert {i["status"] for (_, n), i in sim.instances.items() if n.startswith("shop-")} == {
            "Running"}
        shown = stack()
        assert shown["status"] == "active" and shown["deletion"]["destroying"] is False
        return shown
    return untouched


def ends(chain):
    return [(o["kind"], o["status"]) for o in chain]


def gone(sim):
    return not [n for _, n in sim.instances if n.startswith("shop")] and not [
        key for key in sim.volumes if key[-1].startswith("shop")]


# -- the whole way --------------------------------------------------------------------------------

def test_a_stack_gets_a_last_backup_and_only_then_is_destroyed(
        nightly, plan, apply, follow, newest, stack, sim, monkeypatch):
    planned = plan(kind="delete")
    assert planned["last_backup"] == {
        "state": "take", "asked": "readable", "manifest": "readable", "by": "manifest",
        "target": "nas", "backup": None, "volumes": ["pgdata"], "lost": [], "pre": 0}
    assert planned["actions"][0]["action"] == "confirm-last-backup"
    assert "brought to readable before anything is destroyed" in planned["notes"][0]
    seen, run = {}, dispatcher.run

    def watched(operation_id, **given):
        kind = db.session.get(Operation, operation_id).kind
        db.session.commit()
        seen[kind] = (stack()["status"], stack()["deletion"]["operation"] == operation_id,
                      gone(sim), sim.instance("shop-db")["status"])
        return run(operation_id, **given)
    monkeypatch.setattr(dispatcher, "run", watched)
    chain = follow(apply(planned["id"])["id"])
    assert ends(chain) == [(kind, "completed") for kind in READABLE]
    assert {o["deletion"] for o in chain} == {planned["id"]} and chain[0]["plan"] == planned["id"]
    assert set(seen.values()) == {("deleting", True, False, "Running")} and list(seen) == READABLE
    assert gone(sim)
    last = newest()
    assert last["status"] == "readable" and last["stack_deleted"] is True


@pytest.mark.parametrize("asked, kinds, level", [
    (None, ["backup", "backup-store", "backup-verify", "delete"], "verified"),
    ("readable", READABLE, "readable"),
    ("stored", ["backup", "backup-store", "delete"], "stored"),
    ("none", ["delete"], None)])
def test_a_plan_can_ask_for_less_than_the_manifest_and_says_so(
        verified_shop, plan, apply, follow, newest, sim, copies, asked, kinds, level):
    body = {} if asked is None else {"last_backup": asked}
    planned = plan(kind="delete", **body)
    last = planned["last_backup"]
    assert (last["asked"], last["manifest"], last["by"]) == (
        asked or "verified", "verified", "plan" if asked else "manifest")
    assert last["state"] == ("skipped" if asked == "none" else "take")
    chain = [o for o in follow(apply(planned["id"])["id"])]
    assert ends(chain) == [(kind, "completed") for kind in kinds], chain[-1]["error"]
    assert gone(sim) and copies() == []
    if level is None:
        assert newest()["id"] == verified_shop and last["lost"] == ["pgdata"]
        assert any("this plan says so" in note for note in planned["notes"])
        assert any("is in no last backup, and is lost" in note for note in planned["notes"])
    else:
        assert newest()["id"] != verified_shop and newest()["status"] == level


def test_the_manifest_can_do_without_a_last_backup(api, nightly, put, plan, apply, delete, sim):
    assert put(NIGHTLY.replace("target: nas}", "target: nas, verify: {beforeDelete: false}}")
               ).status_code == 201
    apply(plan()["id"])
    planned = plan(kind="delete")
    assert (planned["last_backup"]["state"], planned["last_backup"]["by"]) == (
        "skipped", "manifest")
    refused = api.post(PLANS, json={"kind": "delete", "last_backup": "stored"}, headers=OPERATOR)
    assert refused.status_code == 422 and "asks for none" in refused.get_json()["detail"]
    assert ends(delete()) == [("delete", "completed")] and gone(sim)


def test_a_stack_without_backups_is_deleted_as_before(shop, plan, delete, sim):
    planned = plan(kind="delete")
    assert planned["last_backup"]["state"] == "none"
    assert planned["last_backup"]["lost"] == ["pgdata"]
    assert "confirm-last-backup" not in {a["action"] for a in planned["actions"]}
    assert ends(delete()) == [("delete", "completed")] and gone(sim)


@pytest.mark.parametrize("body", [
    {"kind": "delete", "last_backup": "verified"}, {"kind": "delete", "last_backup": "best"},
    {"kind": "delete", "last_backup": 1}, {"kind": "apply", "last_backup": "none"}])
def test_more_than_the_manifest_asks_for_is_refused(api, nightly, body):
    answer = api.post(PLANS, json=body, headers=OPERATOR)
    assert (answer.status_code, answer.get_json()["title"]) == (422, "Invalid last_backup")


# -- what stops it leaves the stack as it was -----------------------------------------------------

def _raise(content):
    raise EngineError("the target did not answer")


def _no_freeze(sim, memory):
    sim.hold.add("Creating storage volume snapshot")


def _down(sim, memory):
    memory.down = True


def _spoilt(sim, memory):
    memory.spoil = lambda content: content[:-2000] + bytes(1000) + content[-1000:]


def _unread(sim, memory):
    memory.spoil = _raise


@pytest.mark.parametrize("breaks, kind, status", [
    (_no_freeze, "backup", "unknown"), (_down, "backup-store", "failed"),
    (_spoilt, "backup-check", "failed"), (_unread, "backup-check", "unknown")])
def test_a_last_backup_that_does_not_get_there_destroys_nothing(
        nightly, delete, untouched, sim, memory, breaks, kind, status):
    breaks(sim, memory)
    chain = delete()
    assert ends(chain)[-1][0] == kind and chain[-1]["status"] == status
    assert chain[-1]["next"] is None
    shown = untouched()["deletion"]
    assert shown["status"] == chain[-1]["status"] and shown["error"] == chain[-1]["error"]
    assert shown["finished_at"] and shown["operation"] == chain[-1]["id"]
    memory.down, memory.spoil = False, None
    sim.hold.clear()
    for held in sim.operations.values():
        held["status"] = "Success"
    assert ends(delete()) == [(kind, "completed") for kind in READABLE] and gone(sim)


@pytest.mark.parametrize("breaks, status", [
    (lambda sim, memory: setattr(sim, "isolated", False), "failed"), (_spoilt, "failed"),
    (lambda sim, memory: sim.hold.add(IMPORTING), "unknown")])
def test_a_last_backup_that_does_not_start_destroys_nothing(
        verified_shop, delete, untouched, sim, memory, copies, breaks, status):
    breaks(sim, memory)
    chain = delete()
    assert ends(chain) == [("backup", "completed"), ("backup-store", "completed"),
                           ("backup-verify", status)]
    assert (copies() == []) is (IMPORTING not in sim.hold)      # what Incus still fills stays
    assert untouched()["deletion"]["status"] == status


def test_what_cannot_follow_stops_it(verified_shop, plan, apply, follow, untouched, sim,
                                     monkeypatch):
    """There was memory for the copy when the plan was made, and there is none by now."""
    planned = plan(kind="delete")
    store = runner.advance

    def full(operation):
        if operation.kind == "backup-store":
            sim.memory = {"total": 2 * GiB, "used": 2 * GiB - 2**20}
        return store(operation)
    monkeypatch.setattr(runner, "advance", full)
    chain = follow(apply(planned["id"])["id"])
    assert ends(chain) == [("backup", "completed"), ("backup-store", "completed")]
    shown = untouched()["deletion"]
    assert shown["status"] == "failed" and "memory free" in shown["error"]
    # Every operation of it completed, and whoever follows them has to learn that it stopped.
    assert [o["stopped"] for o in chain] == [
        None, {"status": "failed", "error": shown["error"]}]


def test_a_verified_last_backup_and_no_delete_after_it_is_told(verified_shop, delete, untouched,
                                                               monkeypatch, copies):
    def cannot(*args):
        raise RuntimeError("a bug")
    monkeypatch.setattr(deletion, "_open_delete", cannot)
    chain = delete()
    assert ends(chain)[-1] == ("backup-verify", "completed")
    assert chain[-1]["stopped"]["status"] == "unknown" and copies() == []
    assert untouched()["deletion"]["status"] == "unknown"


@pytest.mark.parametrize("raises, why", [
    (IncusUnreachable("node01 does not answer"), "node01 does not answer"),
    (RuntimeError("a bug"), "internal error (RuntimeError)")])
def test_what_could_not_be_opened_after_it_leaves_it_unknown(
        verified_shop, plan, apply, follow, untouched, monkeypatch, raises, why):
    planned, advance = plan(kind="delete"), runner.advance

    def cannot(*args):
        raise raises

    def then_breaks(operation):
        monkeypatch.setattr(verify, "blockers", cannot)
        advance(operation)
    monkeypatch.setattr(runner, "advance", then_breaks)
    chain = follow(apply(planned["id"])["id"])
    assert ends(chain) == [("backup", "completed"), ("backup-store", "completed")]
    shown = untouched()["deletion"]
    assert shown["status"] == "unknown" and why in shown["error"]
    assert chain[-1]["stopped"]["status"] == "unknown"


def test_a_level_that_was_not_reached_is_seen_before_the_delete_is_opened(
        nightly, delete, untouched, monkeypatch):
    advance = runner.advance

    def lowered(operation):
        if operation.kind == "backup-check":
            db.session.get(Backup, operation.backup_id).status = "stored"
        return advance(operation)
    monkeypatch.setattr(runner, "advance", lowered)
    assert [kind for kind, _ in ends(delete())] == READABLE[:-1]
    assert "readable was asked for" in untouched()["deletion"]["error"]


@pytest.mark.parametrize("breaks, status, why", [
    ("forgotten", "failed", "does not have volume pgdata"),
    ("undescribed", "failed", "does not have its description"),
    ("emptied", "failed", "repository"), ("silent", "unknown", "could not be looked at"),
    ("lowered", "failed", "readable was asked for")])
def test_the_target_is_looked_at_again_before_anything_is_destroyed(
        nightly, delete, untouched, memory, monkeypatch, sim, breaks, status, why):
    confirm = deletion.CONFIRM

    def broken(ctx):
        if breaks in ("forgotten", "undescribed"):
            (kept,) = memory.repositories.values()
            kept.pop(next(id_ for id_, (name, _) in kept.items()
                          if name.endswith(".tar") is (breaks == "forgotten")))
        elif breaks == "emptied":
            memory.repositories.clear()
        elif breaks == "silent":
            memory.fails = {"snapshots"}
        else:
            db.session.get(Backup, db.session.get(
                StackDeletion, ctx.extras["deletion"]).backup_id).status = "stored"
            db.session.commit()
        return confirm.run(ctx)
    monkeypatch.setattr(deletion, "CONFIRM", dataclasses.replace(confirm, run=broken))
    chain = delete()
    assert ends(chain)[-1] == ("delete", status) and why in chain[-1]["error"]
    assert [s["status"] for s in chain[-1]["steps"]] == [status] + ["skipped"] * (
        len(chain[-1]["steps"]) - 1)
    assert untouched()["deletion"]["status"] == status


def test_the_last_backup_takes_no_older_one_away(nightly, put, plan, apply, take, delete, sim,
                                                 memory, api, monkeypatch):
    """The delete may still stop, and the stack then has what it had."""
    monkeypatch.setattr("domains.backups.retention.expired", lambda records, *rest: {
        r.id for r in records if r.id == older})
    older = take()["id"]
    assert put(NIGHTLY.replace("target: nas}", "target: nas, retention: {daily: 1}}")
               ).status_code == 201
    apply(plan()["id"])
    assert ends(delete()) == [(kind, "completed") for kind in READABLE]
    assert older in {b["id"] for b in api.get("/api/v1/backups", headers=VIEWER)
                     .get_json()["backups"]}


def test_a_delete_that_waited_through_the_upgrade_still_ends_the_stack(
        shop, plan, stacks_app, sim, api):
    """Redis kept its job, which names the function that ran a delete until then."""
    planned = plan(kind="delete")
    with stacks_app.app_context():
        kept = db.session.get(Plan, planned["id"])
        kept.status = "applied"
        db.session.get(Stack, kept.stack_id).status = "deleting"
        operation = Operation(stack_id=kept.stack_id, plan_id=kept.id, kind="delete",
                              created_by="t")
        db.session.add(operation)
        db.session.flush()
        runner.add_steps(operation, kept.document["actions"])
        db.session.commit()
        assert stacks.run_operation(operation.id) == "completed"
    with stacks_app.app_context():
        assert db.session.execute(db.select(Stack)).scalar_one().status == "deleted"
    assert gone(sim) and api.get("/api/v1/stacks/shop", headers=VIEWER).status_code == 404


def test_a_delete_that_stopped_is_not_told_once_the_stack_went_on(
        nightly, delete, stack, memory, plan, apply):
    memory.down = True
    delete()
    assert stack()["deletion"]["status"] == "failed"
    apply(plan()["id"])
    assert stack()["deletion"] is None


def test_once_it_destroys_the_stack_says_how_that_went(nightly, delete, stack, sim):
    sim.hold.add("Deleting instance")
    chain = delete()
    assert ends(chain)[-1] == ("delete", "unknown")
    shown = stack()
    assert shown["status"] == "unknown" and shown["deletion"]["destroying"] is True


# -- a worker that dies ---------------------------------------------------------------------------

class _Died(BaseException):
    """The worker's process is gone: nothing more is written."""


STEPS = 15


@pytest.mark.parametrize("nth", range(1, STEPS + 1))
def test_a_worker_that_dies_after_any_step_is_followed_to_the_end(
        nightly, plan, apply, newest, stacks_app, sim, monkeypatch, nth):
    ran, run = [], dispatcher.run

    def dying(action):
        def step(ctx):
            result = action.run(ctx)
            ran.append((action.name, gone(sim)))
            if len(ran) == nth:
                raise _Died
            return result
        return dataclasses.replace(action, run=step)
    monkeypatch.setattr(dispatcher, "run", lambda operation_id, *, actions, **given: run(
        operation_id, actions={n: dying(a) for n, a in actions.items()}, **given))
    planned = plan(kind="delete")
    with pytest.raises(_Died):
        apply(planned["id"])
    with stacks_app.app_context():
        assert len(runner.resume_abandoned(BOTH)) == 1
        found = db.session.get(StackDeletion, planned["id"])
        assert found.status == "completed" and found.destroying
        assert db.session.execute(db.select(db.func.count(Backup.id))).scalar() == 1
    assert gone(sim) and newest()["status"] == "readable"
    confirmed = [name for name, _ in ran].index("confirm-last-backup")
    assert not [name for name, _ in ran[:confirmed] if name in deletion._DESTROYS]


@pytest.mark.parametrize("kind, found_by", [
    ("backup", "long"), ("backup-store", "long"), ("backup-check", "long"),
    ("backup-check", "the clock")])
def test_an_operation_that_was_opened_and_never_queued_is_found(
        nightly, plan, apply, stacks_app, sim, turn, monkeypatch, kind, found_by):
    """The worker dies between the commit that opened the next one and its place in the queue.
    The one that takes its place looks at what its own queue handed over, and so does the clock,
    for a long worker that is not there."""
    planned, following = plan(kind="delete"), runner.queue_following

    def dies(operation):
        if operation.kind == kind:
            raise _Died
        following(operation)
    with monkeypatch.context() as patched:
        patched.setattr(runner, "queue_following", dies)
        with pytest.raises(_Died):
            apply(planned["id"])
    assert not gone(sim)
    if found_by == "the clock":
        turn(MONDAY + timedelta(minutes=5))
    else:
        with stacks_app.app_context():
            assert len(runner.resume_abandoned((found_by,))) == 1
    with stacks_app.app_context():
        assert db.session.get(StackDeletion, planned["id"]).status == "completed"
    assert gone(sim)


# -- meanwhile ------------------------------------------------------------------------------------

def test_nothing_else_begins_on_a_stack_that_is_being_deleted(
        api, nightly, take, plan, sim, stacks_app, monkeypatch, turn, memory):
    """Its last backup is being sent, which holds no stack in any other case."""
    earlier = take()["id"]
    ready, deleting = plan(), plan(kind="delete")
    restoring = api.post("/api/v1/stacks/shop/restore-plans", headers=OPERATOR, json={
        "backup": earlier, "volumes": {"pgdata": "pgdata"}, "accept_unknown_spool": True})
    second = plan(kind="delete", last_backup="none")
    held = []
    monkeypatch.setattr(runner, "queue", lambda operation: held.append(operation.id))
    first = api.post(f"/api/v1/plans/{deleting['id']}/apply", headers=OPERATOR).get_json()
    with stacks_app.app_context():
        operation = db.session.get(Operation, first["id"])
        operation.status = "completed"
        db.session.add(Operation(stack_id=operation.stack_id, kind="backup-store",
                                 deletion_id=operation.deletion_id, status="running",
                                 backup_id=operation.backup_id, created_by="t"))
        db.session.commit()
    before = len(sim.requests)
    for method, path, body in (
            ("post", f"/api/v1/plans/{ready['id']}/apply", None),
            ("post", f"/api/v1/plans/{second['id']}/apply", None),
            ("post", f"/api/v1/plans/{restoring.get_json()['id']}/apply", None),
            ("post", URL, {"target": "nas"}),
            ("post", f"/api/v1/backups/{earlier}/check", None),
            ("post", f"/api/v1/backups/{earlier}/verify", {"accept_unknown_spool": True}),
            ("delete", f"/api/v1/backups/{earlier}", None)):
        answer = getattr(api, method)(path, json=body, headers=ADMIN)
        assert answer.status_code == 409, (path, answer.get_json())
        assert answer.get_json()["title"] == "An operation is open", path
        assert answer.get_json()["operation"] == first["id"] + 1
    assert len(sim.requests) == before
    # The clock's own: the backup of the night and the prune of Sunday are due, and wait.
    turn(MONDAY + timedelta(days=6, hours=20))
    with stacks_app.app_context():
        assert db.session.execute(db.select(db.func.max(Operation.id))).scalar() == first["id"] + 1
    assert memory.pruned == []


# -- the plan -------------------------------------------------------------------------------------

def test_a_plan_that_cannot_have_its_backup_says_what_it_could_have(api, verified_shop, sim):
    def refused(**body):
        answer = api.post(PLANS, json={"kind": "delete", **body}, headers=OPERATOR)
        assert answer.status_code == 409 and answer.get_json()["title"] == "Plan refused"
        return answer.get_json()
    # No memory for a copy: the backup can still be read back.
    sim.memory = {"total": 2 * GiB, "used": 2 * GiB - 2**20}
    answer = refused()
    assert answer["last_backup"] == {"asked": "verified", "manifest": "verified",
                                     "offers": ["readable", "stored", "none"]}
    assert "memory free" in answer["problems"][0]
    # No room to freeze the volume: only going without one is left.
    sim.pools["corral"]["space"]["used"] = sim.pools["corral"]["space"]["total"]
    assert refused()["last_backup"]["offers"] == ["none"]
    assert refused(last_backup="stored")["last_backup"] == {
        "asked": "stored", "manifest": "verified", "offers": ["none"]}
    answer = api.post(PLANS, json={"kind": "delete", "last_backup": "none"}, headers=OPERATOR)
    assert answer.status_code == 201


@pytest.fixture
def half_applied(target, put, apply, plan, sim, memory, moment):
    """Its first apply made the volume and its service, and did not get to the end."""
    def half_applied(text=NIGHTLY):
        target()
        assert put(text).status_code == 201
        sim.fail_create["shop-web"] = "no"
        assert apply(plan()["id"])["status"] == "failed"
        assert {"shop-pgdata"} <= {key[-1] for key in sim.volumes}
    return half_applied


def test_a_stack_whose_first_apply_did_not_complete_has_no_last_backup_and_says_so(
        api, half_applied, plan, delete, sim):
    half_applied()
    answer = api.post(PLANS, json={"kind": "delete"}, headers=OPERATOR)
    assert answer.status_code == 409
    (problem,) = answer.get_json()["problems"]
    assert "revision 1 declares backups" in problem and "pgdata" in problem
    assert answer.get_json()["last_backup"] == {
        "asked": "readable", "manifest": "readable", "offers": ["none"]}
    planned = plan(kind="delete", last_backup="none")
    assert planned["last_backup"]["state"] == "skipped"
    assert planned["last_backup"]["lost"] == ["pgdata"]
    assert ends(delete(last_backup="none")) == [("delete", "completed")] and gone(sim)


def test_it_is_deleted_as_before_when_its_manifest_asks_for_none(half_applied, plan):
    half_applied(NIGHTLY.replace("target: nas}", "target: nas, verify: {beforeDelete: false}}"))
    assert plan(kind="delete")["last_backup"]["state"] == "skipped"


def test_an_apply_that_made_nothing_leaves_nothing_to_back_up(
        target, put, apply, plan, sim, memory, moment):
    target()
    assert put(NIGHTLY).status_code == 201
    sim.fail_create["shop-db"] = "no"
    apply(plan()["id"])
    sim.volumes.clear()
    assert plan(kind="delete")["last_backup"]["state"] == "none"


def test_a_plan_that_is_refused_for_another_reason_offers_nothing(api, nightly, monkeypatch):
    def down(incus, stack):
        raise IncusUnreachable("node01 does not answer")
    monkeypatch.setattr(deletion, "owned_objects", down)
    answer = api.post(PLANS, json={"kind": "delete"}, headers=OPERATOR)
    assert answer.status_code == 409 and "last_backup" not in answer.get_json()
    assert "node01 does not answer" in answer.get_json()["problems"][0]


def test_a_plan_from_before_the_last_backup_is_stale(nightly, plan, apply, stacks_app, sim,
                                                     monkeypatch):
    def without(document):
        return {k: v for k, v in document.items() if k != "last_backup"}
    hashed = planner.plan_hash
    with monkeypatch.context() as older:
        older.setattr(planner, "plan_hash", lambda document, *rest: hashed(
            without(document), *rest))
        planned = plan(kind="delete")
    with stacks_app.app_context():
        kept = db.session.get(Plan, planned["id"])
        kept.document = without(kept.document)
        db.session.commit()
    assert apply(planned["id"], 409)["title"] == "Plan is stale" and not gone(sim)


def test_a_plan_is_stale_when_its_last_backup_is_another_by_now(
        nightly, put, plan, apply, sim):
    planned = plan(kind="delete")
    assert put(NIGHTLY.replace("target: nas}", "target: nas, verify: {beforeDelete: false}}")
               ).status_code == 201
    apply(plan()["id"])
    assert apply(planned["id"], 409)["title"] == "Plan is stale" and not gone(sim)


# -- a delete that was cut ------------------------------------------------------------------------

@pytest.fixture
def cut(nightly, delete, sim, newest):
    """A delete that took its backup and destroyed the volume, and whose last step failed."""
    actions = dict(deletion.ACTIONS)
    remove = actions["delete-volume"]

    def then_dies(ctx):
        result = remove.run(ctx)
        return dispatcher.unknown("nobody knows") if result.status == "succeeded" else result
    with pytest.MonkeyPatch.context() as patched:
        patched.setitem(deletion.ACTIONS, "delete-volume",
                        dataclasses.replace(remove, run=then_dies))
        chain = delete()
    assert ends(chain)[-1] == ("delete", "unknown")
    assert not [key for key in sim.volumes if key[-1] == "shop-pgdata"]
    return newest()["id"]


def test_the_backup_of_a_delete_that_was_cut_is_used_again(cut, plan, delete, sim, newest):
    planned = plan(kind="delete")
    assert (planned["last_backup"]["state"], planned["last_backup"]["backup"]) == ("reuse", cut)
    assert planned["last_backup"]["volumes"] == ["pgdata"] and planned["last_backup"]["lost"] == []
    chain = delete()
    assert ends(chain) == [("delete", "completed")] and gone(sim)
    assert chain[0]["steps"][0]["action"] == "confirm-last-backup"
    assert newest()["id"] == cut


def test_a_later_delete_that_destroyed_nothing_does_not_hide_it(cut, delete, plan, monkeypatch):
    confirm = deletion.CONFIRM
    with monkeypatch.context() as patched:
        patched.setattr(deletion, "CONFIRM", dataclasses.replace(
            confirm, run=lambda ctx: dispatcher.unknown("no answer")))
        assert ends(delete()) == [("delete", "unknown")]
    last = plan(kind="delete")["last_backup"]
    assert (last["state"], last["backup"]) == ("reuse", cut)


def test_the_backup_is_not_used_again_while_a_service_is_left(
        api, nightly, put, plan, apply, delete, sim):
    """The delete was cut after the first instance, the one `pre` runs in. The other one goes on
    writing, and nothing of the data is lost yet."""
    assert put(NIGHTLY.replace("target: nas}", "target: nas, pre: [{service: db, exec: [sync]}]}")
               ).status_code == 201
    apply(plan()["id"])
    remove, done = deletion.ACTIONS["delete-instance"], []

    def then_dies(ctx):
        done.append(remove.run(ctx))
        return dispatcher.unknown("nobody knows")
    with pytest.MonkeyPatch.context() as patched:
        patched.setitem(deletion.ACTIONS, "delete-instance",
                        dataclasses.replace(remove, run=then_dies))
        assert ends(delete())[-1] == ("delete", "unknown")
    left = {n for _, n in sim.instances}
    assert left == {"shop-web"} and [key for key in sim.volumes if key[-1] == "shop-pgdata"]
    answer = api.post(PLANS, json={"kind": "delete"}, headers=OPERATOR)
    assert answer.status_code == 409, answer.get_json()
    assert answer.get_json()["last_backup"]["offers"] == ["none"]
    assert "db" in answer.get_json()["problems"][0]


def test_a_new_backup_is_taken_while_every_volume_is_there(nightly, delete, plan, sim, memory):
    """Cut before it destroyed the data: what the services wrote since is in no backup."""
    sim.hold.add("Deleting instance")
    assert ends(delete())[-1] == ("delete", "unknown")
    sim.hold.clear()
    for held in sim.operations.values():
        held["status"] = "Success"
    assert plan(kind="delete")["last_backup"]["state"] == "take"


@pytest.mark.parametrize("since", ["apply", "restore"])
def test_the_backup_is_not_used_again_after_an_apply_or_a_restore(api, cut, stacks_app, since):
    """It made the volume again, empty or restored: the old backup is not of that one."""
    with stacks_app.app_context():
        last = db.session.execute(db.select(StackDeletion)).scalar_one()
        operation = Operation(stack_id=last.stack_id, kind=since, status="completed",
                              created_by="t")
        if since == "restore":
            restore = Restore(id=last.id, stack_id=last.stack_id, plan_id=last.id, revision=1,
                              status_before="failed", status_at_apply="failed", volumes=[],
                              secrets=[], created_by="t")
            db.session.add(restore)
            db.session.flush()
            operation.kind, operation.restore_id = "restore-import", restore.id
        db.session.add(operation)
        db.session.commit()
    answer = api.post(PLANS, json={"kind": "delete"}, headers=OPERATOR)
    assert answer.status_code == 409
    assert answer.get_json()["last_backup"]["offers"] == ["none"]
    assert "pgdata" in answer.get_json()["problems"][0]


def test_the_backup_of_a_delete_that_destroyed_nothing_is_not_used_again(
        api, nightly, delete, sim, memory, untouched, monkeypatch):
    """The stack went on after it, and somebody deleted the volume in Incus."""
    confirm = deletion.CONFIRM
    with monkeypatch.context() as patched:
        patched.setattr(deletion, "CONFIRM", dataclasses.replace(
            confirm, run=lambda ctx: dispatcher.unknown("no answer")))
        assert ends(delete())[-1] == ("delete", "unknown")
    untouched()
    for key in [key for key in sim.volumes if key[-1] == "shop-pgdata"]:
        del sim.volumes[key]
    answer = api.post(PLANS, json={"kind": "delete"}, headers=OPERATOR)
    assert answer.status_code == 409 and "pgdata" in answer.get_json()["problems"][0]


def test_the_backup_is_not_used_again_when_it_is_worse_than_asked(api, cut, change):
    change(cut, status="stored")
    answer = api.post(PLANS, json={"kind": "delete"}, headers=OPERATOR)
    assert answer.status_code == 409
    assert answer.get_json()["last_backup"]["offers"] == ["stored", "none"]


# -- another stack's things -----------------------------------------------------------------------

def test_a_copy_is_no_part_of_the_stack_it_was_made_from(verified_shop, api, plan, sim, copies,
                                                        follow, delete):
    """The removal of the copy did not end, and the stack is deleted meanwhile."""
    sim.hold.add("Stopping instance")
    body = {"accept_unknown_spool": True}
    follow(api.post(f"/api/v1/backups/{verified_shop}/verify", json=body,
                    headers=OPERATOR).get_json()["operation"])
    sim.hold.clear()
    left = copies()
    assert left
    planned = plan(kind="delete", last_backup="readable")
    assert not [a for a in planned["actions"] if a["target"] in left]
    for held in sim.operations.values():
        held["status"] = "Success"
    assert ends(delete(last_backup="readable"))[-1] == ("delete", "completed")
    assert gone(sim) and copies() == left
    assert all(i["config"][STACK_KEY] for i in sim.instances.values())
