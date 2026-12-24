"""
Stacks end to end against a simulated Incus (PLAN 2.2 to 2.5): revisions, secrets, plan, apply,
the operation's steps, what it leaves in Incus, failures, and delete. Jobs run inline.
"""

import copy
import json
from datetime import UTC, datetime

import pytest

from domains.backups.models import RecoveryKey, Target
from domains.operations import runner
from domains.operations.models import Operation, OperationStep
from domains.stacks import actions, service
from domains.stacks.models import Stack, StackSecret
from infrastructure import probes
from infrastructure.database import db
from shared.encryption import decrypt
from tests.domains.stacks.conftest import ADMIN, MANIFEST, OPERATOR, VIEWER

pytestmark = pytest.mark.postgres
KEY = "user.corral.stack"


def _secret(app, name="db-password"):
    with app.app_context():
        row = db.session.execute(db.select(StackSecret).filter_by(name=name)).scalar_one()
        return decrypt(row.value_encrypted)


def _stack(app, name="shop"):
    with app.app_context():
        stack = service.find_stack(name)
        db.session.expunge(stack)
        return stack


# -- access -----------------------------------------------------------------------------------

@pytest.mark.parametrize("method,path", [
    ("get", "/api/v1/stacks"), ("put", "/api/v1/stacks/shop"), ("get", "/api/v1/stacks/shop"),
    ("post", "/api/v1/stacks/validate"), ("post", "/api/v1/stacks/shop/plans"),
    ("get", "/api/v1/plans/x"), ("post", "/api/v1/plans/x/apply"),
    ("get", "/api/v1/operations/1"), ("post", "/api/v1/operations/1/resume"),
    ("put", "/api/v1/stacks/shop/secrets/x"), ("get", "/api/v1/stacks/shop/revisions"),
])
def test_every_stack_endpoint_needs_a_principal(api, method, path):
    assert getattr(api, method)(path, json={}).status_code == 401


def test_a_viewer_reads_but_cannot_write(api, put, plan):
    assert put().status_code == 201
    assert put(MANIFEST.replace("POSTGRES_DB: shop", "POSTGRES_DB: x"),
               headers=VIEWER).status_code == 403
    assert api.post("/api/v1/stacks/shop/plans", json={}, headers=VIEWER).status_code == 403
    plan_id = plan()["id"]
    assert api.post(f"/api/v1/plans/{plan_id}/apply", headers=VIEWER).status_code == 403
    assert api.get("/api/v1/stacks/shop", headers=VIEWER).status_code == 200
    assert api.get(f"/api/v1/plans/{plan_id}", headers=VIEWER).status_code == 200


# -- validation and revisions -----------------------------------------------------------------

def test_validate_answers_with_problems_and_paths(api):
    response = api.post("/api/v1/stacks/validate", json={"manifest": "kind: Stack\n"},
                        headers=VIEWER)
    assert response.status_code == 422
    assert {p["path"] for p in response.get_json()["problems"]} == {"(root)"}
    ok = api.post("/api/v1/stacks/validate", json={"manifest": MANIFEST}, headers=VIEWER)
    assert ok.get_json()["valid"] is True


def test_revisions_are_kept_as_written_and_an_identical_put_makes_none(api, put):
    first = put(message="first")
    assert first.status_code == 201
    assert first.get_json()["revision"]["number"] == 1
    again = put()
    assert again.status_code == 200 and again.get_json()["created"] is False
    edited = MANIFEST.replace("POSTGRES_DB: shop", "POSTGRES_DB: shop  # renamed later")
    second = put(edited)
    assert second.get_json()["revision"]["number"] == 2
    stored = api.get("/api/v1/stacks/shop/revisions/2", headers=VIEWER).get_json()
    assert stored["manifest"] == edited
    listed = api.get("/api/v1/stacks/shop/revisions", headers=VIEWER).get_json()["revisions"]
    assert [r["number"] for r in listed] == [2, 1]


def test_the_name_in_the_url_must_be_the_manifests(put):
    response = put(name="other")
    assert response.status_code == 422
    assert "names 'shop', not 'other'" in json.dumps(response.get_json())


def _renamed(stack, service_from, service_to, text=MANIFEST):
    return (text.replace("name: shop,", f"name: {stack},")
                .replace(f"    {service_from}:\n", f"    {service_to}:\n")
                .replace(f"${{services.{service_from}.host}}", f"${{services.{service_to}.host}}"))


def test_another_stacks_derived_names_are_refused(put):
    # Stack `shop` with a service `db-main` derives shop-db-main; so does stack `shop-db` with a
    # service `main`. Neither is in Incus yet: the database catches it (ADR 0009).
    assert put(_renamed("shop", "db", "db-main")).status_code == 201
    response = put(_renamed("shop-db", "db", "main"), name="shop-db")
    assert response.status_code == 422
    assert "the instance name shop-db-main is also derived by stack shop" in json.dumps(
        response.get_json())
    assert put(_renamed("shop-db", "db", "other"), name="shop-db").status_code == 201


# -- secrets ----------------------------------------------------------------------------------

def test_a_generated_secret_is_made_once_and_never_shown(api, put, stacks_app):
    put()
    value = _secret(stacks_app)
    assert len(value) == 24
    assert put(MANIFEST.replace("POSTGRES_DB: shop", "POSTGRES_DB: other")).status_code == 201
    assert _secret(stacks_app) == value
    shown = api.get("/api/v1/stacks/shop", headers=VIEWER).get_json()
    assert shown["secrets"] == [{"name": "db-password", "source": "generate", "set": True,
                                 "set_by": "generated", "set_at": shown["secrets"][0]["set_at"]}]
    assert value not in json.dumps(shown)
    refused = api.put("/api/v1/stacks/shop/secrets/db-password", json={"value": "mine"},
                      headers=OPERATOR)
    assert refused.status_code == 409


def test_a_provided_secret_blocks_the_plan_until_it_is_set(api, put, plan, stacks_app):
    text = MANIFEST.replace("    db-password: {generate: {length: 24}}",
                            "    db-password: {provided: true}")
    put(text)
    refused = plan(expect=409)
    assert any("db-password" in p for p in refused["problems"])
    response = api.put("/api/v1/stacks/shop/secrets/db-password",
                       json={"value": "typed-by-ana"}, headers=OPERATOR)
    assert response.status_code == 200
    assert "typed-by-ana" not in response.get_data(as_text=True)
    assert plan()["actions"]
    assert _secret(stacks_app) == "typed-by-ana"


# -- plans ------------------------------------------------------------------------------------

def test_a_plan_for_a_new_stack_creates_volumes_then_services_in_order(put, plan, sim,
                                                                       stacks_app):
    put()
    document = plan()
    assert [(a["action"], a["target"]) for a in document["actions"]] == [
        ("create-volume", "shop-pgdata"),
        ("create-instance", "shop-db"), ("start-instance", "shop-db"),
        ("probe-ready", "shop-db"),
        ("create-instance", "shop-web"), ("write-files", "shop-web"),
        ("start-instance", "shop-web"),
    ]
    assert document["member"] == "node01" and document["revision"] == 1
    assert document["books"] == {"corral": (2 + 4 + 8) * 2**30}
    probe = document["actions"][3]
    assert probe["timeout"] == 5
    web = document["actions"][4]["params"]
    assert web["config"]["environment.DATABASE_URL"] == \
        "postgres://postgres:${secret:db-password}@shop-db.incus/shop"
    assert web["devices"]["root"] == {"type": "disk", "path": "/", "pool": "corral",
                                      "size": "8GiB"}
    assert web["devices"]["eth0"]["network"] == "incusbr0"
    assert web["profiles"] == []
    db_ = document["actions"][1]["params"]
    assert db_["devices"]["vol-pgdata"] == {"type": "disk", "pool": "corral",
                                            "source": "shop-pgdata",
                                            "path": "/var/lib/postgresql/data"}
    assert _secret(stacks_app) not in json.dumps(document)
    assert sim.sent("POST") == [] and sim.sent("DELETE") == []     # a plan writes nothing


def test_a_plan_is_refused_on_a_name_held_by_an_unmanaged_instance(put, plan, sim):
    sim.add_unmanaged("shop-db", project="default")
    put()
    refused = plan(expect=409)
    assert "instance default/shop-db already exists and belongs to nobody (unmanaged)" \
        in refused["problems"]


def test_a_name_held_in_another_project_is_a_conflict_too(put, plan, sim):
    sim.projects.add("team-b")
    sim.add_unmanaged("shop-web", project="team-b")
    put()
    assert any("team-b/shop-web" in p for p in plan(expect=409)["problems"])


def test_a_plan_is_refused_when_the_pool_cannot_hold_it(put, plan, sim):
    sim.pools["corral"]["space"] = {"total": 10 * 2**30, "used": 1 * 2**30}
    put()
    assert any("pool corral on node01 has" in p for p in plan(expect=409)["problems"])


def test_a_plan_is_refused_when_capacity_is_unknown(put, plan, sim):
    sim.pools["corral"]["space"] = {"total": None, "used": None}
    put()
    assert any("unknown" in p for p in plan(expect=409)["problems"])


def test_a_volume_on_another_member_is_counted_where_it_lives(put, plan, sim):
    sim.members.append({**sim.members[0], "server_name": "node02",
                        "url": "https://192.0.2.11:8443", "roles": []})
    sim.volumes[("default", "corral", "other-data")] = {"config": {"size": "1GiB"},
                                                         "location": "node02"}
    put(MANIFEST.replace("member: node01", "member: node02"))
    assert plan()["member"] == "node02"


def test_a_plan_is_refused_without_the_clusters_stack_pool(put, plan, stacks_app):
    from domains.cluster.models import Cluster
    with stacks_app.app_context():
        db.session.execute(db.update(Cluster).values(stack_pool=None))
        db.session.commit()
    put()
    assert any("no stack pool" in p for p in plan(expect=409)["problems"])


def test_a_plan_is_refused_for_an_unknown_project_or_member(put, plan):
    put(MANIFEST.replace("project: default", "project: nope"))
    assert any("project 'nope' does not exist" in p for p in plan(expect=409)["problems"])
    put(MANIFEST.replace("project: default", "project: default").replace(
        "member: node01", "member: node09"))
    assert any("no member 'node09'" in p for p in plan(expect=409)["problems"])


def test_a_group_placement_picks_an_online_member(put, plan, sim):
    put(MANIFEST.replace("{member: node01}", "{group: default}"))
    assert plan()["member"] == "node01"
    sim.members[0]["status"] = "Offline"
    assert any("Online" in p for p in plan(expect=409)["problems"])


# -- apply ------------------------------------------------------------------------------------

def test_apply_builds_the_stack_and_settles_it(api, put, plan, apply, sim, stacks_app):
    put()
    document = plan()
    operation = apply(document["id"])
    assert operation["status"] == "completed", operation
    assert [s["status"] for s in operation["steps"]] == ["succeeded"] * 7
    stack = _stack(stacks_app)
    assert (stack.status, stack.applied_revision, stack.member) == ("active", 1, "node01")

    secret = _secret(stacks_app)
    db_ = sim.instance("shop-db")
    assert db_["status"] == "Running"
    assert db_["config"][KEY] == stack.id
    assert db_["config"]["user.corral.service"] == "db"
    assert db_["config"]["user.corral.revision"] == "1"
    assert db_["config"]["environment.POSTGRES_PASSWORD"] == secret   # rendered at the step
    assert db_["config"]["limits.memory"] == "512MiB"
    assert sim.volumes[("default", "corral", "shop-pgdata")]["config"] == {
        "size": "2GiB", KEY: stack.id, "user.corral.revision": "1",
        "user.corral.volume": "pgdata"}
    assert ("shop-db", ["pg_isready", "-U", "postgres"]) in sim.execs
    pushed = sim.files[("default", "shop-web", "/etc/app/config.ini")]
    assert pushed["mode"] == "0640"
    assert pushed["content"].decode() == (
        f"[db]\nurl = postgres://postgres:{secret}@shop-db.incus/shop\nhome = ${{HOME}}\n")

    # Nothing a reader sees holds the secret: the plan, the operation, the stack.
    for path in (f"/api/v1/plans/{document['id']}", f"/api/v1/operations/{operation['id']}",
                 "/api/v1/stacks/shop"):
        assert secret not in api.get(path, headers=VIEWER).get_data(as_text=True)

    # The next plan is empty, and applying a plan twice is refused.
    assert plan()["actions"] == []
    apply(document["id"], expect=409)


def test_apply_refuses_a_plan_whose_inputs_changed(put, plan, apply, sim, stacks_app):
    put()
    document = plan()
    sim.add_unmanaged("shop-web")          # someone took a name after the plan was read
    refused = apply(document["id"], expect=409)
    assert refused["title"] == "Plan refused now"
    assert sim.sent("POST") == []

    sim.instances.clear()
    put()
    first = plan()
    put(MANIFEST.replace("POSTGRES_DB: shop", "POSTGRES_DB: shop2"))   # a new revision
    second = plan()
    assert apply(first["id"], expect=202)["status"] == "completed"     # its revision still stands
    assert apply(second["id"], expect=409)["title"] in ("Plan is stale", "Plan refused now")


def test_apply_refuses_a_plan_whose_hash_no_longer_matches(put, plan, apply, sim):
    put()
    document = plan()
    sim.networks["incusbr0"]["config"]["dns.domain"] = "lan"   # every service host changes
    refused = apply(document["id"], expect=409)
    assert refused["title"] == "Plan is stale"
    assert sim.sent("POST") == []
    assert apply(document["id"], expect=409)["title"] == "Plan not ready"
    assert "shop-db.lan" in json.dumps(plan()["actions"])


def test_one_operation_per_stack(put, plan, apply, sim, stacks_app):
    put()
    first = plan()
    with stacks_app.app_context():
        stack = service.find_stack("shop")
        db.session.add(Operation(stack_id=stack.id, plan_id=first["id"], kind="apply",
                                 status="running", created_by="someone"))
        db.session.commit()
    second = plan()
    refused = apply(second["id"], expect=409)
    assert refused["title"] == "An operation is open"


def test_a_failed_step_skips_the_rest_and_a_new_plan_resumes(put, plan, apply, sim,
                                                             stacks_app):
    sim.fail_create["shop-web"] = "Failed creating instance: no space"
    put()
    operation = apply(plan()["id"])
    assert operation["status"] == "failed"
    statuses = [(s["action"], s["status"]) for s in operation["steps"]]
    assert statuses[:4] == [("create-volume", "succeeded"), ("create-instance", "succeeded"),
                            ("start-instance", "succeeded"), ("probe-ready", "succeeded")]
    assert statuses[4] == ("create-instance", "failed")
    assert statuses[5:] == [("write-files", "skipped"), ("start-instance", "skipped")]
    assert "no space" in operation["error"]
    assert _stack(stacks_app).status == "failed"
    assert sim.sent("DELETE") == []              # no rollback of what was built

    del sim.fail_create["shop-web"]
    resumed = plan()
    assert [(a["action"], a["target"]) for a in resumed["actions"]] == [
        ("create-instance", "shop-web"), ("write-files", "shop-web"),
        ("start-instance", "shop-web")]
    assert apply(resumed["id"])["status"] == "completed"
    assert _stack(stacks_app).status == "active"


def test_a_timed_out_step_is_unknown_and_authorises_nothing(put, plan, apply, sim, stacks_app,
                                                            monkeypatch):
    monkeypatch.setitem(actions.ACTIONS, "start-instance",
                        actions.Action("start-instance", 1, actions.start_instance))
    sim.hold.add("Starting instance")
    put()
    document = plan()
    operation = apply(document["id"])
    assert operation["status"] == "unknown"
    step = next(s for s in operation["steps"] if s["status"] == "unknown")
    assert step["action"] == "start-instance"
    assert "nothing is concluded" in step["detail"]
    assert step["incus_operation"].startswith("/1.0/operations/")   # recorded before the wait
    assert sim.sent("DELETE") == []
    assert _stack(stacks_app).status == "unknown"


def test_a_vanished_operation_is_settled_by_the_object(put, plan, apply, sim):
    sim.vanish.add("Creating instance")
    put()
    operation = apply(plan()["id"])
    assert operation["status"] == "completed"
    created = [s for s in operation["steps"] if s["action"] == "create-instance"]
    assert all("vanished; the object confirms it" in s["detail"] for s in created)


def test_a_vanished_operation_the_object_does_not_confirm_is_unknown(put, plan, apply, sim):
    sim.vanish.add("Starting instance")
    sim.hold.add("Starting instance")       # incusd restarted: the start never happened
    put()
    operation = apply(plan()["id"])
    step = next(s for s in operation["steps"] if s["action"] == "start-instance")
    assert step["status"] == "unknown"
    assert "does not confirm it" in step["detail"]
    assert operation["status"] == "unknown"


def test_a_failing_ready_probe_fails_the_step(put, plan, apply, sim):
    sim.exec_returns["shop-db"] = [1]
    put(MANIFEST.replace("timeout: 5s", "timeout: 1s"))
    operation = apply(plan()["id"])
    probe = next(s for s in operation["steps"] if s["action"] == "probe-ready")
    assert probe["status"] == "failed"
    assert "exec returned 1" in probe["detail"]
    assert operation["status"] == "failed"


def test_a_probe_that_cannot_run_is_unknown_not_failed(put, plan, apply, monkeypatch):
    monkeypatch.setattr(probes, "tcp", lambda *a, **k: (probes.UNKNOWN, "no route"))
    put(MANIFEST.replace("ready: {exec: [pg_isready, -U, postgres], timeout: 5s}",
                         "ready: {tcp: {port: 5432}, timeout: 1s}"))
    operation = apply(plan()["id"])
    probe = next(s for s in operation["steps"] if s["action"] == "probe-ready")
    assert probe["status"] == "unknown"
    assert operation["status"] == "unknown"


def test_errors_are_redacted_before_they_are_stored(put, plan, apply, sim, stacks_app):
    put()
    secret = _secret(stacks_app)
    sim.fail_create["shop-db"] = f"bad config value {secret}"
    operation = apply(plan()["id"])
    assert secret not in json.dumps(operation)
    assert "bad config value ***" in operation["error"]


# -- the ownership guard, at the step ----------------------------------------------------------

def test_a_step_refuses_an_object_that_is_not_the_stacks(put, plan, apply, sim, stacks_app):
    put()
    apply(plan()["id"])
    stranger = "22222222-2222-4222-8222-222222222222"
    sim.instance("shop-web")["config"][KEY] = stranger          # it changed hands
    with stacks_app.app_context():
        stack = service.find_stack("shop")
        operation = db.session.execute(db.select(Operation)).scalars().first()
        step = OperationStep(operation_id=operation.id, position=99, action="delete-instance",
                             target="shop-web", summary="test", timeout_seconds=10,
                             params={"project": "default", "member": "node01",
                                     "name": "shop-web", "service": "web", "slot": None})
        db.session.add(step)
        db.session.commit()
        from domains.cluster.connection import incus_for, registered_cluster
        from domains.operations.dispatcher import StepContext
        with incus_for(registered_cluster()) as incus:
            context = StepContext(step, incus, {"stack": stack.id, "revision": 1,
                                                "secrets": dict}, None)
            sim.instance("shop-web")["status"] = "Stopped"
            from infrastructure.incus import OwnershipError
            with pytest.raises(OwnershipError, match="belongs to stack 2222"):
                actions.delete_instance(context)
    assert sim.instance("shop-web") is not None


# -- delete -----------------------------------------------------------------------------------

def _of_a_restore(sim, name, **keys):
    (own,) = [v for v in sim.volumes.values() if v["config"].get("user.corral.volume")]
    sim.volumes[("default", "corral", name)] = {"config": {
        "user.corral.stack": own["config"]["user.corral.stack"], "user.corral.role": "pgdata",
        "size": "2GiB", **{f"user.corral.{key}": value for key, value in keys.items()}}}


def test_apply_waits_for_a_restore_that_did_not_finish(put, plan, apply, sim):
    """A volume a restore imported and never put in place is that restore's to finish or to
    delete (ADR 0020): until then the stack's own volume may not be where a plan expects it."""
    put()
    apply(plan()["id"])
    _of_a_restore(sim, "corral-restore-aaaaaaaa-0", restore="aaaaaaaa-0000")
    refused = plan(expect=409)
    assert refused["problems"] == [
        "restore aaaaaaaa-0000 did not finish: continue it or delete what it left (the stack's "
        "page), then plan again"]


def test_what_a_restore_kept_is_no_plans_business(put, plan, apply, sim):
    """Kept volumes carry the stack's key and no `user.corral.volume`: no conflict, no work."""
    put()
    apply(plan()["id"])
    _of_a_restore(sim, "corral-replaced-aaaaaaaa-0", replaced="aaaaaaaa-0000")
    assert plan()["actions"] == []


# -- a change that touches nothing in Incus -------------------------------------------------------

BACKED = MANIFEST.replace("pgdata: {size: 2GiB}", "pgdata: {size: 2GiB, backup: true}") + (
    "  backups:\n    schedule: '0 3 * * *'\n    target: nas\n"
    "    pre: [{service: db, exec: [sh, -c, 'pg_dump shop > /var/lib/postgresql/data/dump']}]\n")


@pytest.fixture
def nas(stacks_app):
    with stacks_app.app_context():
        db.session.add_all([
            Target(name="nas", kind="ftp", prefix="corral", settings_encrypted="",
                   created_by="test"),
            RecoveryKey(key_encrypted="", downloaded_at=datetime.now(UTC))])
        db.session.commit()


def test_backups_are_added_to_an_applied_stack_without_an_update(api, put, plan, apply, sim,
                                                                 stacks_app, nas):
    put()
    apply(plan()["id"])
    before = copy.deepcopy(sim.instances)
    assert put(BACKED).status_code == 201
    document = plan()
    assert document["actions"] == []
    assert document["notes"] == [
        "backups: `0 3 * * *` to nas, keeps daily 7, reads the newest back `0 5 * * 0`, volumes "
        "pgdata, a last backup before a delete",
        "backups: pre runs in db: sh -c 'pg_dump shop > /var/lib/postgresql/data/dump' (at most "
        "10m)"]
    operation = apply(document["id"])
    assert operation["status"] == "completed" and operation["steps"] == []
    assert _stack(stacks_app).applied_revision == 2
    assert copy.deepcopy(sim.instances) == before
    # The instances still name revision 1, and the next plan finds nothing to do either.
    put(BACKED.replace("0 3 * * *", "0 4 * * *").replace("target: nas", "target: nas\n"
                                                         "    retention: {daily: 2, monthly: 1}"))
    again = plan()
    assert again["actions"] == [] and again["notes"][2] == (
        "backups were: `0 3 * * *` to nas, keeps daily 7, reads the newest back `0 5 * * 0`, "
        "volumes pgdata, a last backup before a delete")
    apply(again["id"])
    put(MANIFEST)
    (note,) = plan()["notes"]
    assert "no backup is taken on a schedule any more" in note


def test_backups_with_another_change_are_still_an_update(put, plan, apply, nas):
    put()
    apply(plan()["id"])
    put(BACKED.replace("POSTGRES_DB: shop", "POSTGRES_DB: other"))
    assert any("phase 3" in p for p in plan(expect=409)["problems"])


def test_a_key_that_is_no_revision_is_not_the_same_revision(put, plan, apply, sim, nas):
    """Anybody with access to Incus may write the key."""
    put()
    apply(plan()["id"])
    sim.instance("shop-db")["config"]["user.corral.revision"] = "1 or so"
    put(BACKED)
    assert any("phase 3" in p for p in plan(expect=409)["problems"])


def test_backups_need_a_target_and_the_recovery_key_downloaded(put, plan, apply, nas,
                                                               stacks_app):
    put(BACKED.replace("target: nas", "target: s3"))
    assert plan(expect=409)["problems"] == ["spec.backups.target: no backup target 's3'"]
    with stacks_app.app_context():
        db.session.execute(db.update(RecoveryKey).values(downloaded_at=None))
        db.session.commit()
    put(BACKED)
    (problem,) = plan(expect=409)["problems"]
    assert problem.startswith("spec.backups: the recovery key was not downloaded yet")


def test_delete_destroys_everything_and_frees_the_name(api, put, plan, apply, sim, stacks_app):
    put()
    apply(plan()["id"])
    old_id = _stack(stacks_app).id
    sim.add_unmanaged("bystander")
    document = plan(kind="delete")
    assert [(a["action"], a["target"]) for a in document["actions"]] == [
        ("stop-instance", "shop-db"), ("delete-instance", "shop-db"),
        ("stop-instance", "shop-web"), ("delete-instance", "shop-web"),
        ("delete-volume", "shop-pgdata"), ("verify-released", "shop")]
    operation = apply(document["id"])
    assert operation["status"] == "completed", operation
    assert sim.instance("shop-db") is None and sim.instance("shop-web") is None
    assert sim.volumes == {}
    assert sim.instance("bystander") is not None
    with stacks_app.app_context():
        assert db.session.get(Stack, old_id).status == "deleted"
        assert db.session.execute(db.select(StackSecret)).scalars().all() == []
    assert api.get("/api/v1/stacks/shop", headers=VIEWER).status_code == 404
    again = put()
    assert again.status_code == 201
    assert again.get_json()["stack"]["id"] != old_id


def test_a_delete_that_leaves_something_does_not_free_the_name(put, plan, apply, sim,
                                                               stacks_app, monkeypatch):
    put()
    apply(plan()["id"])
    original = actions.ACTIONS["delete-volume"]
    monkeypatch.setitem(actions.ACTIONS, "delete-volume", actions.Action(
        "delete-volume", 10, lambda ctx: actions.succeeded("pretended")))
    operation = apply(plan(kind="delete")["id"])
    assert operation["status"] == "failed"
    assert "still in Incus with this stack's key: volume default/shop-pgdata" \
        in operation["error"]
    assert _stack(stacks_app).status == "failed"
    monkeypatch.setitem(actions.ACTIONS, "delete-volume", original)
    assert apply(plan(kind="delete")["id"])["status"] == "completed"


def test_deleting_a_stack_that_was_never_applied(put, plan, apply, stacks_app):
    put()
    document = plan(kind="delete")
    assert [a["action"] for a in document["actions"]] == ["verify-released"]
    assert apply(document["id"])["status"] == "completed"
    with stacks_app.app_context():
        assert service.find_stack("shop") is None


def test_resume_refuses_a_finished_operation(api, put, plan, apply):
    put()
    operation = apply(plan()["id"])
    response = api.post(f"/api/v1/operations/{operation['id']}/resume", headers=OPERATOR)
    assert response.status_code == 409


# -- a worker that died mid-operation -------------------------------------------------------------

def _abandoned(stacks_app, plan, apply, monkeypatch):
    """An applied plan whose job never ran, as if the worker died before or during it."""
    monkeypatch.setattr(runner, "queue", lambda operation: None)
    operation = apply(plan()["id"])
    monkeypatch.undo()
    return operation["id"]


def test_resume_finishes_an_operation_a_dead_worker_left(api, put, plan, apply, sim, stacks_app,
                                                         monkeypatch):
    put()
    operation_id = _abandoned(stacks_app, plan, apply, monkeypatch)
    with stacks_app.app_context():
        steps = db.session.execute(db.select(OperationStep).filter_by(
            operation_id=operation_id).order_by(OperationStep.position)).scalars().all()
        # The dead worker had created the volume, then started creating db and recorded the
        # Incus operation, which has since vanished; Incus finished the create on its own.
        steps[0].status = "succeeded"
        steps[1].status = "running"
        steps[1].incus_operation = "/1.0/operations/gone-since"
        stack = service.find_stack("shop")
        sim.volumes[("default", "corral", "shop-pgdata")] = {"config": {
            "size": "2GiB", KEY: stack.id, "user.corral.volume": "pgdata"}}
        sim.instances[("default", "shop-db")] = sim._instance(
            "shop-db", "default", {KEY: stack.id, "user.corral.service": "db"},
            {"root": {"type": "disk", "pool": "corral", "size": "4GiB"}}, "container")
        db.session.commit()
    creates_before = len([r for r in sim.sent("POST") if r.url.path == "/1.0/instances"])
    response = api.post(f"/api/v1/operations/{operation_id}/resume", headers=OPERATOR)
    assert response.status_code == 202, response.get_json()
    resumed = api.get(f"/api/v1/operations/{operation_id}", headers=VIEWER).get_json()
    assert resumed["status"] == "completed", resumed
    assert resumed["steps"][1]["detail"] == "instance shop-db is already there"
    creates = [r for r in sim.sent("POST") if r.url.path == "/1.0/instances"]
    assert [json.loads(r.content)["name"] for r in creates[creates_before:]] == ["shop-web"]


def test_resume_is_refused_while_a_worker_holds_the_operation(api, put, plan, apply,
                                                              stacks_app, monkeypatch):
    from infrastructure.redis import get_redis
    put()
    operation_id = _abandoned(stacks_app, plan, apply, monkeypatch)
    with stacks_app.app_context():
        get_redis().set(f"corral:operation:{operation_id}", "another-worker", ex=30)
    try:
        response = api.post(f"/api/v1/operations/{operation_id}/resume", headers=OPERATOR)
        assert response.status_code == 409
        assert response.get_json()["title"] == "Being run"
        with stacks_app.app_context():
            assert runner.resume_abandoned() == []
    finally:
        with stacks_app.app_context():
            get_redis().delete(f"corral:operation:{operation_id}")
    with stacks_app.app_context():
        assert runner.resume_abandoned() == [operation_id]
        assert db.session.get(Operation, operation_id).status == "completed"


def test_the_operation_lock_is_short_and_released(put, plan, apply, stacks_app):
    from infrastructure.redis import get_redis
    put()
    operation = apply(plan()["id"])
    with stacks_app.app_context():
        assert not get_redis().exists(f"corral:operation:{operation['id']}")
    assert runner.LOCK_TTL <= 60 and runner.LOCK_RENEW < runner.LOCK_TTL / 2


def test_a_living_worker_keeps_its_lock(stacks_app, monkeypatch):
    import time

    from infrastructure.redis import get_redis
    monkeypatch.setattr(runner, "LOCK_TTL", 1)
    monkeypatch.setattr(runner, "LOCK_RENEW", 0.2)
    with stacks_app.app_context():
        lock = get_redis().lock("corral:operation:test-renew", timeout=1, blocking=False,
                                thread_local=False)
        assert lock.acquire()
        renewer = runner.Renewer(lock)
        renewer.start()
        time.sleep(1.6)
        assert get_redis().exists("corral:operation:test-renew")   # renewed past its TTL
        renewer.stop.set()
        renewer.join()
        time.sleep(1.2)
        assert not get_redis().exists("corral:operation:test-renew")   # a dead one expires


# -- what the cluster map draws of a stack (docs/design.md, "Mapa") -------------------------

def _listed(api, name="shop"):
    stacks = api.get("/api/v1/stacks", headers=VIEWER).get_json()["stacks"]
    return next(s for s in stacks if s["name"] == name)


def test_a_stack_never_applied_draws_no_services(api, put):
    put()
    assert _listed(api)["services"] == []


def test_the_map_reads_the_applied_revision_and_its_references(api, put, plan, apply):
    put()
    assert apply(plan()["id"])["status"] == "completed"
    services = {s["name"]: s for s in _listed(api)["services"]}
    assert services["web"] == {"name": "web", "instances": ["shop-web"], "refs": ["db"],
                               "routes": []}
    assert services["db"]["refs"] == []
    # A newer revision that is not applied yet changes nothing on the map.
    put(MANIFEST.replace("${services.db.host}", "db.example"))
    assert {s["name"]: s["refs"] for s in _listed(api)["services"]}["web"] == ["db"]


def test_a_reference_in_a_file_alone_is_a_reference(api, put, plan, apply):
    text = MANIFEST.replace(
        'DATABASE_URL: "postgres://postgres:${secret:db-password}@${services.db.host}/shop"',
        "DATABASE_URL: none")
    put(text)
    assert apply(plan()["id"])["status"] == "completed"
    assert {s["name"]: s["refs"] for s in _listed(api)["services"]}["web"] == ["db"]


def test_a_blue_green_service_may_be_either_slot(api, put, plan, apply):
    put(MANIFEST.replace("    web:\n", "    web:\n      update: blue-green\n"))
    assert apply(plan()["id"])["status"] == "completed"
    web = next(s for s in _listed(api)["services"] if s["name"] == "web")
    assert web["instances"] == ["shop-web-a", "shop-web-b"]


@pytest.mark.parametrize("name", ["corral-verify-1", "corral-canary-1", "ingress-node09"])
def test_the_names_corral_gives_are_no_stacks(put, name):
    answer = put(MANIFEST.replace("name: shop", f"name: {name}"), name=name)
    assert answer.status_code == 422 and "names starting with" in str(answer.get_json())
    # The word is free where corral does not use it.
    assert put(MANIFEST.replace("name: shop", "name: corral-verified"),
               name="corral-verified").status_code == 201


def test_the_isolated_network_is_never_the_stacks_network(api, sim):
    """Every stack made from then on would reach nothing, and its neighbours the copies."""
    sim.networks["corral-verify"] = {"name": "corral-verify", "type": "bridge", "managed": True,
                                     "config": {"user.corral.role": "isolation"}}
    sim.networks["lan"] = {"name": "lan", "type": "bridge", "managed": True, "config": {}}
    refused = api.put("/api/v1/cluster/settings", json={"stack_network": "corral-verify"},
                      headers=ADMIN)
    assert refused.status_code == 422 and refused.get_json()["title"] == "Not a network for stacks"
    assert api.put("/api/v1/cluster/settings", json={"stack_network": "lan"},
                   headers=ADMIN).status_code == 200
