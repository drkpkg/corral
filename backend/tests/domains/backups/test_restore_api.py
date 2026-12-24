"""Restoring a backup (ADR 0020, "Restore" and "As built: step 3"), through the API and against
the simulated Incus.

The tests that ask for `restic` go through the real FTP server and the real restic, as the backup
tests do: the whole way into the same stack and into a new one, a damaged pack, a target that
does not answer, and what is written of the secrets. The others keep their backups in memory
(tests/domains/backups/engine.py): their subject is the plan, the steps and what a cut leaves,
and the real engine takes over ten seconds for each of them."""

import io
import json
import re
from contextlib import contextmanager

import httpx
import pytest

from domains.backups import (
    archive,
    importing,
    restore,
    restore_actions,
    restore_plan,
    upkeep,
    upkeep_actions,
    usage,
)
from domains.backups import service as backups
from domains.backups.models import Backup, RecoveryKey, Restore
from domains.backups.port import EngineError
from domains.cluster.connection import incus_for, registered_cluster
from domains.operations import dispatcher, runner
from domains.operations.models import Operation, OperationStep
from domains.stacks import service as stacks
from domains.stacks.models import Plan, Stack
from infrastructure.database import db
from infrastructure.incus import IncusUnreachable
from infrastructure.incus.ownership import REPLACED_KEY, RESTORE_KEY, ROLE_KEY, STACK_KEY
from shared.encryption import decrypt
from shared.problem_details import ProblemDetailError
from tests.domains.backups.conftest import DATA, MARKED
from tests.domains.backups.engine import MemoryEngine
from tests.domains.backups.engine import Target as MemoryTarget
from tests.domains.stacks.conftest import ADMIN, OPERATOR, VIEWER
from tests.infrastructure.incus.simulated import IMPORTING

pytestmark = pytest.mark.postgres

OLD = b"written after the backup was taken"
COPY = MARKED.replace("name: shop", "name: copy")
TWO = MARKED.replace(
    "    pgdata: {size: 2GiB, backup: true}\n",
    "    pgdata: {size: 2GiB, backup: true}\n    logs: {size: 1GiB, backup: true}\n").replace(
    "        - {volume: pgdata, path: /var/lib/postgresql/data}\n",
    "        - {volume: pgdata, path: /var/lib/postgresql/data}\n"
    "        - {volume: logs, path: /var/log/postgresql}\n")
VOLUME_KEY = "user.corral.volume"
IDMAP = '[{"Isuid":true,"Isgid":true,"Hostid":1000000,"Nsid":0,"Maprange":1000000000}]'
SWAP = ["stop-instance", "keep-volume", "place-volume", "point-devices", "mark-placed",
        "start-instance", "probe-ready"]


@pytest.fixture
def restic():
    """Asked for by a test that goes through the real restic and the FTP server's files."""


@pytest.fixture(autouse=True)
def engine(request, monkeypatch):
    if "restic" in request.fixturenames:
        return None
    kept = MemoryTarget()
    monkeypatch.setattr(backups, "repository", kept.engine)
    return kept


@pytest.fixture
def backed(api, target, shop, take):
    """A stored backup of `shop`, whose volume has changed since."""
    target()
    take()
    (backup,) = api.get("/api/v1/backups", headers=VIEWER).get_json()["backups"]
    assert backup["status"] == "stored" and backup["restorable"] is True
    shop["data"] = OLD
    return backup


@pytest.fixture
def ask(api):
    def ask(stack="shop", expect=201, **body):
        """A new restore goes on without knowing the room Incus spools in, as on a member that
        has no backups volume, unless the test says otherwise. A plan that continues asks for
        nothing: it holds what the restore's last plan was allowed."""
        if "backup" in body:
            body.setdefault("accept_unknown_spool", True)
        response = api.post(f"/api/v1/stacks/{stack}/restore-plans", json=body, headers=OPERATOR)
        assert response.status_code == expect, response.get_json()
        return response.get_json()
    return ask


@pytest.fixture
def planned(ask, backed):
    return ask(backup=backed["id"], volumes={"pgdata": "pgdata"})


@pytest.fixture
def held(monkeypatch):
    """Nothing runs by itself: the operations that would be queued are listed instead."""
    queued = []
    monkeypatch.setattr(runner, "queue", lambda operation: queued.append(operation.id))
    return queued


def operation(api, operation_id):
    return api.get(f"/api/v1/operations/{operation_id}", headers=VIEWER).get_json()


def stack_of(api, name="shop"):
    return api.get(f"/api/v1/stacks/{name}", headers=VIEWER).get_json()


def restores(api, name="shop"):
    return api.get(f"/api/v1/stacks/{name}/restores", headers=VIEWER).get_json()


def volume(sim, name):
    return sim.volumes.get(("default", "corral", name))


def of_restore(sim):
    return {name: v for (_, _, name), v in sim.volumes.items()
            if RESTORE_KEY in v["config"] or REPLACED_KEY in v["config"]}


def steps(described):
    return [(s["action"], s["status"]) for s in described["steps"]]


def password(app, name="shop"):
    with app.app_context():
        return stacks.secret_values(stacks.get_stack(name).id)["db-password"]


def set_password(app, name, value):
    """As a restore sets it: the API never sets a generated secret by hand."""
    with app.app_context():
        stacks.replace_secret_values(stacks.get_stack(name).id, {"db-password": value}, "test")
        db.session.commit()


def run(app, operation_id):
    with app.app_context():
        return restore.run_operation(operation_id)


def finished(api, sim, planned, data=DATA, old=OLD):
    """The restore of `planned` is in place: the data, what was kept, and the services."""
    (entry,) = planned["volumes"]
    current = volume(sim, entry["name"])
    assert current["data"] == data and current["config"][VOLUME_KEY] == "pgdata"
    assert not {RESTORE_KEY, REPLACED_KEY, ROLE_KEY} & current["config"].keys()
    assert volume(sim, entry["incoming"]) is None
    kept = volume(sim, entry["kept"])
    assert kept["data"] == old and VOLUME_KEY not in kept["config"]
    assert kept["config"][REPLACED_KEY] == planned["restore"]
    assert kept["config"][ROLE_KEY] == "pgdata"
    database = sim.instance("shop-db")
    assert database["status"] == "Running"
    assert database["devices"]["vol-pgdata"]["source"] == entry["name"]
    assert stack_of(api)["status"] == "active"
    (listed,) = [r for r in restores(api)["restores"] if r["id"] == planned["restore"]]
    assert listed["status"] == "completed" and listed["error"] is None
    assert listed["continuable"] is False


# -- into the same stack --------------------------------------------------------------------------

def test_a_restore_replaces_the_data_and_keeps_what_it_replaced(
        api, restic, backed, planned, apply, sim, plan, stacks_app):
    before = password(stacks_app)
    restore_id = planned["id"]
    assert planned["kind"] == "restore" and planned["status"] == "ready"
    assert planned["restore"] == restore_id and planned["continues"] is None
    assert planned["backup"]["id"] == backed["id"] and planned["backup"]["same_stack"] is True
    assert planned["backup"]["stack"] == "shop" and planned["backup"]["target"] == "nas"
    (entry,) = planned["volumes"]
    assert {key: entry[key] for key in ("from", "to", "mode", "name", "pool", "size",
                                        "backup_size", "incoming", "kept", "imported")} == {
        "from": "pgdata", "to": "pgdata", "mode": "replace", "name": "shop-pgdata",
        "pool": "corral", "size": "2GiB", "backup_size": "2GiB",
        "incoming": f"corral-restore-{restore_id[:8]}-0",
        "kept": f"corral-replaced-{restore_id[:8]}-0", "imported": False}
    assert entry["bytes"] > len(DATA)
    assert planned["secrets"] == [{"name": "db-password", "state": "same"}]
    # Only the service that mounts the volume is stopped.
    assert planned["services"] == [{"service": "db", "instance": "shop-db", "status": "Running",
                                    "stop": True, "start": True, "probe": "exec"}]
    (space,) = planned["space"]
    assert space == {"pool": "corral", "member": "node01", "needed": 2 * 2**30,
                     "free": space["free"]} and 100 * 2**30 < space["free"] < 200 * 2**30
    assert planned["books"] == {"corral": 2 * 2**30}
    assert [(a["action"], a["phase"]) for a in planned["actions"]] == [
        ("import-volume", "import"), *((action, "swap") for action in SWAP)]
    assert planned["spool"] == {"member": "node01", "volume": None, "needed": entry["bytes"],
                                "free": None, "accepted": True}
    (note,) = planned["notes"]
    assert "Incus on node01 writes each archive whole to its backups directory" in note
    assert api.get(f"/api/v1/plans/{restore_id}", headers=VIEWER).get_json() == planned

    first = apply(restore_id)
    assert first["kind"] == "restore-import" and first["restore"] == restore_id
    first = operation(api, first["id"])
    assert first["status"] == "completed" and steps(first) == [("import-volume", "succeeded")]
    second = operation(api, first["next"])
    assert second["kind"] == "restore" and second["restore"] == restore_id
    assert second["plan"] is None and second["next"] is None
    assert second["status"] == "completed", second
    assert steps(second) == [(action, "succeeded") for action in SWAP]

    finished(api, sim, planned)
    assert volume(sim, "shop-pgdata")["config"] == {
        STACK_KEY: volume(sim, entry["kept"])["config"][STACK_KEY], "user.corral.revision": "1",
        VOLUME_KEY: "pgdata", "size": "2GiB"}
    assert sim.instance("shop-web")["status"] == "Running"
    assert password(stacks_app) == before                   # into the same stack, none is set
    assert stack_of(api)["last_operation"]["kind"] == "restore"
    assert api.get(f"/api/v1/plans/{restore_id}", headers=VIEWER).get_json()["status"] == "applied"

    # What it kept is no plan's business: an apply plan has nothing to do, and no conflict.
    assert plan()["actions"] == []
    listed = restores(api)
    assert listed["incus"] == "ok" and listed["reason"] is None and listed["unrecorded"] == []
    (shown,) = listed["restores"]
    assert shown["backup"] == {"id": backed["id"], "stack": "shop",
                               "created_at": backed["created_at"]}
    assert shown["operation"] == second["id"] and shown["discardable"] is True
    assert shown["volumes"] == [{"role": "pgdata", "from": "pgdata", "incoming": None, "kept": {
        "name": entry["kept"], "pool": "corral", "member": "node01", "size": "2GiB",
        "used": 64 * 2**20}}]


def test_the_volumes_id_map_travels_with_the_backup(api, target, take, shop, ask, apply, sim,
                                                    stacks_app):
    """Imported without it, the files would belong to other users (lab, 2026-12-23)."""
    shop["config"]["volatile.idmap.last"] = IDMAP
    target()
    take()
    (backup,) = api.get("/api/v1/backups", headers=VIEWER).get_json()["backups"]
    with stacks_app.app_context():
        assert db.session.get(Backup, backup["id"]).volumes[0]["idmap"] == IDMAP
    del shop["config"]["volatile.idmap.last"]
    planned = ask(backup=backup["id"], volumes={"pgdata": "pgdata"})
    assert IDMAP not in json.dumps(planned)
    apply(planned["id"])
    assert volume(sim, "shop-pgdata")["config"]["volatile.idmap.last"] == IDMAP
    assert volume(sim, "shop-pgdata")["data"] == DATA


def test_where_the_device_does_not_follow_the_rename_it_is_only_confirmed(api, planned, apply,
                                                                          sim):
    sim.rename_follows = False
    second = operation(api, operation(api, apply(planned["id"])["id"])["next"])
    assert second["status"] == "completed"
    assert "already name" in next(s["detail"] for s in second["steps"]
                                  if s["action"] == "point-devices")
    finished(api, sim, planned)


# -- into another stack ---------------------------------------------------------------------------

def test_a_stack_that_was_never_applied_is_restored_into_and_then_applied(
        api, restic, backed, put, ask, apply, plan, sim, stacks_app):
    put(COPY, name="copy")
    assert password(stacks_app, "copy") != password(stacks_app)
    planned = ask("copy", backup=backed["id"], volumes={"pgdata": "pgdata"})
    (entry,) = planned["volumes"]
    assert entry["mode"] == "create" and entry["kept"] is None and entry["name"] == "copy-pgdata"
    assert planned["backup"]["same_stack"] is False and planned["services"] == []
    assert planned["secrets"] == [{"name": "db-password", "state": "set"}]
    assert planned["from_revision"] is None and planned["member"] == "node01"
    assert [a["action"] for a in planned["actions"]] == ["import-volume", "place-volume",
                                                         "set-secrets", "mark-placed"]
    first = operation(api, apply(planned["id"])["id"])
    second = operation(api, first["next"])
    assert (first["status"], second["status"]) == ("completed", "completed"), second
    assert password(stacks_app, "copy") == password(stacks_app)
    assert password(stacks_app) not in json.dumps([planned, first, second])

    made = volume(sim, "copy-pgdata")
    assert made["data"] == DATA and made["config"][VOLUME_KEY] == "pgdata"
    assert made["config"]["size"] == "2GiB" and RESTORE_KEY not in made["config"]
    assert made["config"][STACK_KEY] != volume(sim, "shop-pgdata")["config"][STACK_KEY]
    assert of_restore(sim) == {}                            # nothing replaced, nothing kept
    assert volume(sim, "shop-pgdata")["data"] == OLD        # the source stack is not touched
    stack = stack_of(api, "copy")
    assert stack["status"] == "new" and stack["member"] == "node01"

    # The apply creates no volume, and gives the services the backup's password.
    applying = plan("copy")
    assert [a["action"] for a in applying["actions"] if "volume" in a["action"]] == []
    apply(applying["id"])
    assert stack_of(api, "copy")["status"] == "active"
    database = sim.instance("copy-db")
    assert database["config"]["environment.POSTGRES_PASSWORD"] == password(stacks_app)
    assert database["devices"]["vol-pgdata"]["source"] == "copy-pgdata"
    assert volume(sim, "copy-pgdata")["data"] == DATA


def test_a_secret_is_not_changed_under_instances_made_with_another(api, backed, put, plan, apply,
                                                                   ask, stacks_app):
    """Their environment and files were written with the current value (PLAN phase 3)."""
    put(COPY, name="copy")
    apply(plan("copy")["id"])
    refused = ask("copy", 409, backup=backed["id"], volumes={"pgdata": "pgdata"})
    assert refused["title"] == "Plan refused"
    (problem,) = refused["problems"]
    assert "db-password" in problem and "instances" in problem

    # With the same value there is nothing to set, and the restore replaces the volume.
    set_password(stacks_app, "copy", password(stacks_app))
    planned = ask("copy", backup=backed["id"], volumes={"pgdata": "pgdata"})
    assert planned["secrets"] == [{"name": "db-password", "state": "same"}]
    assert planned["volumes"][0]["mode"] == "replace"
    assert "set-secrets" not in [a["action"] for a in planned["actions"]]


def test_into_the_same_stack_a_secret_that_differs_stays_and_is_noted(api, backed, ask,
                                                                      stacks_app):
    set_password(stacks_app, "shop", "changed-since-the-backup")
    planned = ask(backup=backed["id"], volumes={"pgdata": "pgdata"})
    assert planned["secrets"] == [{"name": "db-password", "state": "differs"}]
    assert any("db-password" in note and "stays" in note for note in planned["notes"])
    assert "set-secrets" not in [a["action"] for a in planned["actions"]]


# -- where Incus spools the archive ---------------------------------------------------------------

SPOOL = "corral/spool"
MAP = {"pgdata": "pgdata"}


def spool(sim, used=1000, size="1GiB", made=True):
    """node01 keeps its backups on a volume, as `storage.backups_volume` says."""
    sim.server_config["node01"] = {"storage.backups_volume": SPOOL}
    if made:
        sim.volumes[("default", "corral", "spool")] = {
            "config": {"size": size} if size else {}, "location": "node01"}
    sim.volume_used["spool"] = used


def test_a_restore_is_not_planned_on_room_that_nobody_can_read(api, backed, ask, apply, sim):
    """With no backups volume the archive goes to the member's own disk, and Incus does not say
    what is free there. The plan is made only when the request says to go on without it."""
    for said in (False, "true", 1, None):
        refused = ask(expect=409, backup=backed["id"], volumes=MAP, accept_unknown_spool=said)
        assert refused["title"] == "Plan refused"
        (problem,) = refused["problems"]
        assert "no storage.backups_volume is set" in problem and "node01" in problem
        assert "accept_unknown_spool" in problem
        # Whoever asks reads the unknown here, not in the sentence.
        assert refused["spool"] == {"member": "node01", "volume": None, "free": None,
                                    "needed": backed["volumes"][0]["bytes"], "accepted": False}
    body = {"backup": backed["id"], "volumes": MAP}
    assert api.post("/api/v1/stacks/shop/restore-plans", json=body,
                    headers=OPERATOR).status_code == 409
    planned = ask(backup=backed["id"], volumes=MAP, accept_unknown_spool=True)
    assert planned["spool"] == {"member": "node01", "volume": None, "free": None,
                                "needed": planned["volumes"][0]["bytes"], "accepted": True}
    assert any("goes on without knowing it" in note for note in planned["notes"])
    apply(planned["id"])
    finished(api, sim, planned)


def test_the_largest_archive_is_booked_on_the_members_backups_volume(api, backed, ask, apply,
                                                                     sim):
    spool(sim)
    planned = ask(backup=backed["id"], volumes=MAP, accept_unknown_spool=False)
    assert planned["spool"] == {"member": "node01", "volume": SPOOL, "free": 2**30 - 1000,
                                "needed": planned["volumes"][0]["bytes"], "accepted": False}
    assert planned["notes"] == []
    sim.volume_used["spool"] = 5000         # what is free moves while the plan is read
    apply(planned["id"])
    finished(api, sim, planned)


def test_a_backups_volume_without_room_refuses_the_plan_whatever_was_asked(api, backed, ask,
                                                                          apply, sim):
    spool(sim)
    planned = ask(backup=backed["id"], volumes=MAP)
    spool(sim, used=2**30 - 1000)
    refused = ask(expect=409, backup=backed["id"], volumes=MAP, accept_unknown_spool=True)
    (problem,) = refused["problems"]
    assert f"{SPOOL}, has 1000 B free" in problem and "accept_unknown_spool" not in problem
    assert refused["spool"]["free"] == 1000 and refused["spool"]["volume"] == SPOOL
    # And the plan made while there was room is not applied now.
    refused = apply(planned["id"], 409)
    assert refused["title"] == "Plan refused now" and SPOOL in refused["problems"][0]


@pytest.mark.parametrize("volume", [{"used": None}, {"size": None}, {"made": False}],
                         ids=["no use measured", "no quota", "no such volume"])
def test_a_backups_volume_whose_room_cannot_be_read_is_an_unknown(api, backed, ask, sim,
                                                                  volume):
    spool(sim, **volume)
    refused = ask(expect=409, backup=backed["id"], volumes=MAP, accept_unknown_spool=False)
    (problem,) = refused["problems"]
    assert f"the room left on its volume {SPOOL} could not be read" in problem
    assert "accept_unknown_spool" in problem
    planned = ask(backup=backed["id"], volumes=MAP)
    assert planned["spool"] == {"member": "node01", "volume": SPOOL, "free": None,
                                "needed": planned["volumes"][0]["bytes"], "accepted": True}


def test_room_that_is_no_longer_known_refuses_the_apply_of_a_plan_that_knew_it(api, backed, ask,
                                                                              apply, sim):
    spool(sim)
    planned = ask(backup=backed["id"], volumes=MAP)     # asked to go on, and had no need to
    assert planned["spool"]["accepted"] is False
    spool(sim, used=None)
    refused = apply(planned["id"], 409)
    assert refused["title"] == "Plan refused now" and "could not be read" in refused["problems"][0]


def test_a_plan_that_continues_holds_what_its_restore_was_allowed(api, planned, apply, ask, sim):
    """Nobody is asked again for the same archives on the same member."""
    sim.fail_import = "Create custom volume from backup: no room"
    apply(planned["id"])
    sim.fail_import = None
    again = ask(**{"continue": planned["id"]})
    assert again["spool"] == planned["spool"] and again["spool"]["accepted"] is True
    assert operation(api, apply(again["id"])["id"])["status"] == "completed"
    finished(api, sim, planned)


def test_a_stack_corral_runs_for_itself_is_not_restored_into(api, backed, ask):
    """An ingress's volume holds the CA that corral's routes are signed by."""
    made = api.post("/api/v1/cluster/members/node01/ingress", headers=ADMIN)
    assert made.status_code == 201 and made.get_json()["stack"] == "ingress-node01"
    refused = ask("ingress-node01", 409, backup=backed["id"], volumes={"pgdata": "caddy-data"})
    assert refused["title"] == "Plan refused"
    assert refused["problems"] == ["ingress-node01 is a stack corral runs for itself, and is "
                                   "not restored into"]
    assert "spool" not in refused           # it was refused before anything was read
    options = api.get(f"/api/v1/backups/{backed['id']}/restore-options", headers=VIEWER)
    assert [target["stack"] for target in options.get_json()["targets"]] == ["shop"]


# -- what is refused before any plan --------------------------------------------------------------

HELD = [{"name": "pgdata", "size": "2GiB"}, {"name": "logs", "size": "1GiB"}]
DECLARED = {"pgdata": {"size": "2GiB"}, "logs": {"size": "1GiB"}, "small": {"size": "1GiB"}}


@pytest.mark.parametrize("wanted, problem", [
    ({"pgdata": "pgdata"}, "volume logs of the backup is not mapped"),
    ({"pgdata": "pgdata", "logs": "logs", "ghost": "small"}, "the backup has no volume ghost"),
    ({"pgdata": "pgdata", "logs": "nowhere"}, "logs: the stack declares no volume nowhere"),
    ({"pgdata": "pgdata", "logs": 7}, "logs: the stack declares no volume 7"),
    ({"pgdata": "pgdata", "logs": "pgdata"}, "pgdata and logs both go to volume pgdata"),
    ({"pgdata": "small", "logs": "logs"}, "pgdata: volume small is 1GiB, smaller than the 2GiB"),
])
def test_each_fault_of_a_volume_map_is_named(wanted, problem):
    (found,) = restore.map_problems(HELD, DECLARED, wanted)
    assert found.startswith(problem)


def test_a_map_that_fits_has_no_problem():
    assert restore.map_problems(HELD, DECLARED, {"pgdata": "pgdata", "logs": "small"}) == []
    assert restore.map_problems(HELD, DECLARED, {"pgdata": "pgdata", "logs": "logs"}) == []


def test_a_bad_request_or_map_makes_no_plan(api, backed, ask, stacks_app):
    assert ask(expect=422)["title"] == "Missing fields"
    assert ask(expect=422, backup=backed["id"])["title"] == "Missing fields"
    assert ask(expect=422, backup=backed["id"], volumes=["pgdata"])["title"] == "Missing fields"
    assert ask(expect=422, backup=backed["id"], volumes={}, **{"continue": "x"})[
        "title"] == "Missing fields"
    not_json = api.post("/api/v1/stacks/shop/restore-plans", data="x", headers=OPERATOR)
    assert not_json.status_code == 400 and not_json.get_json()["title"] == "Expected a JSON object"
    refused = ask(expect=422, backup=backed["id"], volumes={"pgdata": "nowhere"})
    assert refused["title"] == "Invalid volume map"
    assert refused["problems"] == ["pgdata: the stack declares no volume nowhere"]
    assert ask(expect=422, backup=backed["id"], volumes={})["title"] == "Invalid volume map"
    assert ask("nowhere", 404, backup=backed["id"], volumes={})["title"] == "No such stack"
    assert ask(expect=404, backup="none", volumes={})["title"] == "No such backup"
    assert ask(expect=404, **{"continue": "none"})["title"] == "No such restore"
    with stacks_app.app_context():
        assert db.session.execute(db.select(Plan).filter_by(kind="restore")).first() is None


def _only_backup(change):
    backup = db.session.execute(db.select(Backup)).scalar_one()
    change(backup)
    db.session.commit()


@pytest.mark.parametrize("change", [
    lambda b: setattr(b, "status", "failed"), lambda b: setattr(b, "status", "unknown"),
    lambda b: setattr(b, "status", "running"), lambda b: setattr(b, "description", None),
    lambda b: setattr(b, "volumes", [{**b.volumes[0], "stored": None}]),
    # Taken before corral recorded the id map.
    lambda b: setattr(b, "volumes", [{k: v for k, v in b.volumes[0].items() if k != "idmap"}]),
])
def test_only_a_complete_backup_is_restored(api, backed, ask, stacks_app, change):
    with stacks_app.app_context():
        _only_backup(change)
    refused = ask(expect=409, backup=backed["id"], volumes={"pgdata": "pgdata"})
    assert refused["title"] == "Not a complete backup" and refused["detail"]
    options = api.get(f"/api/v1/backups/{backed['id']}/restore-options", headers=VIEWER).get_json()
    assert options["backup"]["restorable"] is False and options["refusal"] == refused["detail"]


def test_a_backup_that_cannot_be_read_now_concludes_nothing(api, restic, backed, ask, server,
                                                            stacks_app):
    server.stop()
    refused = ask(expect=503, backup=backed["id"], volumes={"pgdata": "pgdata"})
    assert refused["title"] == "Backup could not be read"
    with stacks_app.app_context():
        assert db.session.execute(db.select(Plan).filter_by(kind="restore")).first() is None


def test_a_description_of_another_backup_is_refused(api, backed, ask, take, stacks_app):
    take()
    with stacks_app.app_context():
        newest, first = db.session.execute(
            db.select(Backup).order_by(Backup.created_at.desc())).scalars().all()
        first.description = newest.description
        db.session.commit()
        first_id = first.id
    refused = ask(expect=409, backup=first_id, volumes={"pgdata": "pgdata"})
    assert refused["title"] == "Description does not match"


def _describe_again(engine, change):
    """What the target holds as the backup's description, changed. Its secrets stay sealed."""
    for kept in engine.repositories.values():
        for stored, (name, content) in list(kept.items()):
            if name == "description.json":
                described = json.loads(content)
                change(described)
                kept[stored] = (name, json.dumps(described).encode())


@pytest.mark.parametrize("change", [
    lambda described: described["stack"].update(id="another-stack"),
    lambda described: described["stack"].pop("id"),
    lambda described: described.update(stack="shop")], ids=["another id", "no id", "no stack"])
def test_a_description_of_another_stack_is_refused(api, backed, ask, engine, change):
    """Whether the secrets stay or are set is the database's to say, and a description that
    names another stack is not this backup's."""
    _describe_again(engine, change)
    refused = ask(expect=409, backup=backed["id"], volumes=MAP)
    assert refused["title"] == "Description does not match"


def test_the_form_gets_its_targets_from_the_database(api, backed, put, sim):
    put(COPY, name="copy")
    put(MARKED.replace("name: shop", "name: tiny").replace("size: 2GiB", "size: 1GiB"),
        name="tiny")
    before = len(sim.requests)
    options = api.get(f"/api/v1/backups/{backed['id']}/restore-options", headers=VIEWER)
    assert options.status_code == 200 and len(sim.requests) == before
    options = options.get_json()
    assert options["backup"]["id"] == backed["id"] and options["refusal"] is None
    assert options["backup"]["volumes"][0]["size"] == "2GiB"
    assert options["targets"] == [
        {"stack": "shop", "same": True, "status": "active", "revision": 1, "applied": True,
         "open_operation": None, "unfinished_restore": None,
         "volumes": [{"name": "pgdata", "size": "2GiB", "pool": "corral"}]},
        {"stack": "copy", "same": False, "status": "new", "revision": 1, "applied": False,
         "open_operation": None, "unfinished_restore": None,
         "volumes": [{"name": "pgdata", "size": "2GiB", "pool": "corral"}]},
        {"stack": "tiny", "same": False, "status": "new", "revision": 1, "applied": False,
         "open_operation": None, "unfinished_restore": None,
         "volumes": [{"name": "pgdata", "size": "1GiB", "pool": "corral"}]},
    ]
    missing = api.get("/api/v1/backups/none/restore-options", headers=VIEWER)
    assert missing.status_code == 404 and missing.get_json()["title"] == "No such backup"


# -- what a plan refuses --------------------------------------------------------------------------

def test_it_is_refused_without_room_or_on_an_unknown(api, backed, ask, sim):
    sim.pools["corral"]["space"]["used"] = 199 * 2**30
    refused = ask(expect=409, backup=backed["id"], volumes={"pgdata": "pgdata"})
    assert refused["title"] == "Plan refused" and "MiB free" in refused["problems"][0]
    sim.pools["corral"]["space"]["used"] = None
    refused = ask(expect=409, backup=backed["id"], volumes={"pgdata": "pgdata"})
    assert "unknown" in refused["problems"][0]


def test_it_is_refused_when_its_names_are_held_or_its_volume_is_mounted_elsewhere(
        api, backed, ask, sim, monkeypatch):
    monkeypatch.setattr(restore.uuid, "uuid4", lambda: "cccccccc-0000-4000-8000-000000000003")
    sim.volumes[("default", "corral", "corral-restore-cccccccc-0")] = {"config": {}}
    sim.volumes[("default", "corral", "corral-replaced-cccccccc-0")] = {
        "config": {STACK_KEY: "another"}}
    sim.add_unmanaged("stranger")
    sim.instance("stranger")["devices"]["d"] = {"type": "disk", "pool": "corral",
                                                "source": "shop-pgdata", "path": "/d"}
    sim.instance("shop-db")["status"] = "Frozen"
    refused = ask(expect=409, backup=backed["id"], volumes={"pgdata": "pgdata"})
    assert sorted(refused["problems"]) == [
        "instance default/stranger, which is not this stack's, mounts shop-pgdata",
        "instance shop-db mounts a volume to replace and is Frozen; it has to be running or "
        "stopped",
        "volume default/corral-replaced-cccccccc-0 already exists and belongs to stack another",
        "volume default/corral-restore-cccccccc-0 already exists and belongs to nobody "
        "(unmanaged)",
    ]


def test_it_is_refused_while_two_volumes_are_the_stacks_same_volume(api, backed, ask, sim):
    """It would replace one of them, and the other would stay as a second current volume."""
    stack = volume(sim, "shop-pgdata")["config"][STACK_KEY]
    sim.volumes[("default", "corral", "stray")] = {
        "config": {STACK_KEY: stack, VOLUME_KEY: "pgdata"}}
    refused = ask(expect=409, backup=backed["id"], volumes=MAP)
    assert refused["problems"] == [
        "two volumes carry user.corral.volume=pgdata: shop-pgdata, stray"]


def test_it_is_refused_when_the_stacks_volume_is_not_where_the_stack_is(api, backed, ask, sim):
    """Every step names the stack's member: the swap would fail with the services stopped."""
    volume(sim, "shop-pgdata")["location"] = "node02"
    refused = ask(expect=409, backup=backed["id"], volumes=MAP)
    assert refused["problems"] == ["volume shop-pgdata is in project default on node02 in pool "
                                   "corral, not in default on node01 in corral"]


def test_it_starts_only_from_the_stacks_own_volume_or_from_none(api, backed, ask, sim):
    """The derived name holds a volume of this stack that is not its current one."""
    config = volume(sim, "shop-pgdata")["config"]
    del config[VOLUME_KEY]
    config.update({REPLACED_KEY: "zzzzzzzz", ROLE_KEY: "pgdata"})
    refused = ask(expect=409, backup=backed["id"], volumes=MAP)
    assert refused["problems"] == ["volume pgdata: shop-pgdata is another; a restore starts "
                                   "from the stack's own volume, or from none"]


# -- the plan and what it was made from -----------------------------------------------------------

def _resize(sim, app):
    volume(sim, "shop-pgdata")["config"]["size"] = "3GiB"


def _stop(sim, app):
    sim.instance("shop-db")["status"] = "Stopped"


def _repoint(sim, app):
    sim.instance("shop-web")["devices"]["extra"] = {
        "type": "disk", "pool": "corral", "source": "something", "path": "/x"}


def _secret(sim, app):
    set_password(app, "shop", "another")


def _kept_by_another(sim, app):
    stack = volume(sim, "shop-pgdata")["config"][STACK_KEY]
    sim.volumes[("default", "corral", "corral-replaced-zzzzzzzz-0")] = {
        "config": {STACK_KEY: stack, REPLACED_KEY: "zzzzzzzz", ROLE_KEY: "pgdata"}}


@pytest.mark.parametrize("change", [_resize, _stop, _repoint, _secret, _kept_by_another])
def test_a_plan_is_stale_once_what_it_read_changed(api, planned, apply, sim, stacks_app,
                                                   change):
    change(sim, stacks_app)
    assert apply(planned["id"], 409)["title"] == "Plan is stale"
    assert apply(planned["id"], 409)["title"] == "Plan not ready"
    assert stack_of(api)["status"] == "active" and of_restore(sim).keys() <= {
        "corral-replaced-zzzzzzzz-0"}
    assert restores(api)["restores"] == []


def test_a_plan_that_would_be_refused_now_is_not_applied(api, planned, apply, sim, stacks_app):
    stack = volume(sim, "shop-pgdata")["config"][STACK_KEY]
    sim.volumes[("default", "corral", "corral-restore-zzzzzzzz-0")] = {
        "config": {STACK_KEY: stack, RESTORE_KEY: "zzzzzzzz", ROLE_KEY: "pgdata"}}
    refused = apply(planned["id"], 409)
    assert refused["title"] == "Plan refused now"
    assert "restore zzzzzzzz did not finish" in refused["problems"][0]
    assert api.get(f"/api/v1/plans/{planned['id']}", headers=VIEWER).get_json()[
        "status"] == "stale"


def _let_go(backup, record):
    """What retention or an admin's delete does to a backup, in a transaction of its own."""
    with db.engine.begin() as other:
        other.execute(db.update(Backup).filter_by(id=backup).values(status="deleting") if record
                      else db.delete(Backup).filter_by(id=backup))


@pytest.mark.parametrize("when", ["before", "while the plan is made again"])
@pytest.mark.parametrize("record, why", [(True, "deleting"), (False, "o such backup|is gone")])
def test_a_plan_is_not_applied_once_its_backup_is_being_deleted(
        api, planned, apply, sim, stacks_app, monkeypatch, record, why, when):
    backup, whole = planned["backup"]["id"], restore._compute
    if when == "before":
        with stacks_app.app_context():
            _let_go(backup, record)
    else:
        def compute(*args):
            made = whole(*args)
            _let_go(backup, record)
            return made
        monkeypatch.setattr(restore, "_compute", compute)
    refused = apply(planned["id"], 409)
    assert refused["title"] == "Plan refused now"
    assert re.search(why, refused["problems"][0])
    assert api.get(f"/api/v1/plans/{planned['id']}", headers=VIEWER).get_json()[
        "status"] == "stale"
    assert of_restore(sim) == {} and stack_of(api)["status"] == "active"


def test_a_backup_that_a_restore_reads_is_not_deleted(api, backed, put, ask, apply, sim, held,
                                                      stacks_app, engine):
    """The restore is into another stack, and `shop` itself has nothing open."""
    put(COPY, name="copy")
    planned = ask("copy", backup=backed["id"], volumes=MAP)
    opened = apply(planned["id"])["id"]
    url = f"/api/v1/backups/{backed['id']}"
    refused = api.delete(url, headers=ADMIN)
    assert refused.status_code == 409 and refused.get_json()["title"] == "The backup is in use"
    assert refused.get_json()["operation"] == opened
    (shown,) = api.get("/api/v1/stacks/shop/backups", headers=VIEWER).get_json()["backups"]
    assert shown["status"] == "stored" and shown["deletable"] is False
    with stacks_app.app_context():
        assert usage.needed() == {backed["id"]} == set(usage.readers())
        # Retention looks again once it has the record: the restore came after its decision.
        upkeep_actions._mark([backed["id"]])
        assert db.session.get(Backup, backed["id"]).status == "stored"
        restore.run_operation(opened)
        restore.run_operation(held[-1])
        assert usage.needed() == set()
        upkeep_actions._mark([backed["id"]])
        assert db.session.get(Backup, backed["id"]).status == "deleting"
    assert volume(sim, "copy-pgdata")["data"] == DATA


def _restoring(shown, stacks_app):
    """What applying that plan commits, in a transaction of its own."""
    def then(other):
        copy, backup = shown["stack_id"], shown["backup"]["id"]
        other.execute(db.insert(Restore).values(
            id=shown["id"], stack_id=copy, backup_id=backup, plan_id=shown["id"], revision=1,
            status_before="new", status_at_apply="new", volumes=[], secrets=[],
            created_by="ana"))
        other.execute(db.insert(Operation).values(
            stack_id=copy, restore_id=shown["id"], kind="restore-import", created_by="ana"))
    return then


@pytest.fixture
def into_a_copy(put, ask, backed, stacks_app):
    """A plan that restores `shop`'s backup into another stack, with the id of that stack."""
    put(COPY, name="copy")
    shown = ask("copy", backup=backed["id"], volumes=MAP)
    with stacks_app.app_context():
        return {**shown, "stack_id": stacks.get_stack("copy").id}


def test_a_delete_waits_for_a_restore_that_is_being_accepted(api, into_a_copy, meets,
                                                             stacks_app):
    """One of the two has the backup's record first, and the other sees what it did."""
    backup = into_a_copy["backup"]["id"]
    refused = meets(lambda: api.delete(f"/api/v1/backups/{backup}", headers=ADMIN),
                    db.select(Backup.id).filter_by(id=backup),
                    _restoring(into_a_copy, stacks_app))
    assert refused.status_code == 409 and refused.get_json()["title"] == "The backup is in use"


def test_retention_waits_for_a_restore_that_is_being_accepted(into_a_copy, meets, stacks_app):
    backup = into_a_copy["backup"]["id"]

    def mark():
        with stacks_app.app_context():
            upkeep_actions._mark([backup])
            return db.session.get(Backup, backup).status
    assert meets(mark, db.select(Backup.id).filter_by(id=backup),
                 _restoring(into_a_copy, stacks_app)) == "stored"


def test_a_restore_waits_for_a_retention_that_is_deciding(into_a_copy, apply, meets, sim):
    backup = into_a_copy["backup"]["id"]
    refused = meets(lambda: apply(into_a_copy["id"], 409), db.select(Backup.id).filter_by(
        id=backup), lambda other: other.execute(
        db.update(Backup).filter_by(id=backup).values(status="deleting")))
    assert refused["title"] == "Plan refused now" and "deleting" in refused["problems"][0]
    assert of_restore(sim) == {}


def test_a_prune_waits_for_a_restore_into_another_stack(into_a_copy, apply, held, stacks_app):
    """It reads without a lock, and a prune moves what it reads."""
    opened = apply(into_a_copy["id"])["id"]
    with stacks_app.app_context():
        with pytest.raises(ProblemDetailError) as refused:
            upkeep.open_prune(backups.locked_stack(stacks.get_stack("shop").id), "schedule")
        assert refused.value.title == "The backup is in use"
        assert refused.value.extra["operation"] == opened       # the clock waits for that one
        db.session.rollback()
        restore.run_operation(opened)
        restore.run_operation(held[-1])
        assert upkeep.open_prune(backups.locked_stack(stacks.get_stack("shop").id), "schedule")


def _prune(stacks_app):
    """Opens the weekly prune of `shop` and answers its id, or why it was refused."""
    with stacks_app.app_context():
        try:
            made = upkeep.open_prune(backups.locked_stack(stacks.get_stack("shop").id),
                                     "schedule").id
        except ProblemDetailError as error:
            db.session.rollback()
            return error.title, error.extra["operation"]
        db.session.commit()
        return made


def _end(stacks_app, operation_id):
    with stacks_app.app_context():
        db.session.get(Operation, operation_id).status = "completed"
        db.session.commit()


@pytest.mark.parametrize("kind", ["backup-prune", "backup-forget"])
def test_a_restore_is_refused_while_a_prune_moves_what_it_reads(
        api, into_a_copy, apply, held, stacks_app, kind):
    """The prune began first, on the backup's own stack, which the restore does not hold."""
    pruning = _prune(stacks_app)
    with stacks_app.app_context():
        db.session.get(Operation, pruning).kind = kind
        db.session.commit()
    refused = apply(into_a_copy["id"], 409)
    assert (refused["title"], refused["operation"]) == ("An operation is open", pruning)
    # It only has to wait: the plan is as good as it was.
    assert api.get(f"/api/v1/plans/{into_a_copy['id']}",
                   headers=VIEWER).get_json()["status"] == "ready"
    _end(stacks_app, pruning)
    assert apply(into_a_copy["id"])["kind"] == "restore-import"


def test_a_continuation_that_only_reads_secrets_waits_for_a_prune_too(
        api, backed, put, ask, apply, engine, stacks_app, monkeypatch):
    put(COPY, name="copy")
    planned = ask("copy", backup=backed["id"], volumes=MAP)
    queued = []
    monkeypatch.setattr(runner, "queue", lambda operation: queued.append(operation.id))
    assert run(stacks_app, apply(planned["id"])["id"]) == "completed"
    engine.down = True
    assert run(stacks_app, queued[-1]) == "failed"
    engine.down = False
    again = ask("copy", **{"continue": planned["id"]})
    assert "import-volume" not in [a["action"] for a in again["actions"]]
    assert "set-secrets" in [a["action"] for a in again["actions"]]
    pruning = _prune(stacks_app)
    assert apply(again["id"], 409)["operation"] == pruning
    _end(stacks_app, pruning)
    assert run(stacks_app, apply(again["id"])["id"]) == "completed"


def test_a_prune_and_a_restore_that_begin_together_see_each_other(into_a_copy, apply, meets,
                                                                 stacks_app):
    rows = db.select(Backup.id).filter_by(id=into_a_copy["backup"]["id"])
    shop = db.select(Stack.id).filter_by(name="shop").scalar_subquery()
    refused = meets(lambda: apply(into_a_copy["id"], 409), rows,
                    lambda other: other.execute(db.insert(Operation).values(
                        id=9000, stack_id=shop, kind="backup-prune", created_by="schedule")))
    assert (refused["title"], refused["operation"]) == ("An operation is open", 9000)
    _end(stacks_app, 9000)
    title, _ = meets(lambda: _prune(stacks_app), rows, _restoring(into_a_copy, stacks_app))
    assert title == "The backup is in use"


def test_a_backup_is_kept_only_for_a_stacks_latest_restore_and_while_the_stack_is_there(
        api, into_a_copy, apply, ask, plan, sim, stacks_app):
    """An older restore is never continued, and neither is one of a deleted stack."""
    backup = into_a_copy["backup"]["id"]

    def needed():
        with stacks_app.app_context():
            return usage.needed()
    sim.fail_import = "Create custom volume from backup: no room"
    apply(into_a_copy["id"])
    assert needed() == {backup}
    sim.fail_import = None
    apply(ask("copy", backup=backup, volumes=MAP)["id"])
    assert needed() == set()
    sim.fail_import = "Create custom volume from backup: no room"
    apply(ask("copy", backup=backup, volumes=MAP)["id"])
    assert needed() == {backup}
    sim.fail_import = None
    apply(plan("copy", kind="delete")["id"])
    assert needed() == set()


def test_a_backup_is_kept_for_the_restore_that_would_be_continued_from_it(
        api, planned, apply, ask, sim, stacks_app):
    sim.fail_import = "Create custom volume from backup: no room"
    assert operation(api, apply(planned["id"])["id"])["status"] == "failed"
    with stacks_app.app_context():
        assert usage.readers() == {} and usage.needed() == {planned["backup"]["id"]}
    sim.fail_import = None
    apply(ask(**{"continue": planned["id"]})["id"])
    with stacks_app.app_context():
        assert usage.needed() == set()


def test_a_plan_is_not_applied_once_its_stack_was_deleted(api, backed, put, plan, ask, apply,
                                                         sim):
    """Nothing of it was in Incus before or after, so what the plan read still matches."""
    put(COPY, name="copy")
    planned = ask("copy", backup=backed["id"], volumes=MAP)
    assert operation(api, apply(plan("copy", kind="delete")["id"])["id"])["status"] == "completed"
    refused = apply(planned["id"], 409)
    assert refused["title"] == "Stack deleted"
    assert volume(sim, "copy-pgdata") is None and of_restore(sim) == {}
    assert restores(api)["restores"] == []


def test_a_plan_is_kept_when_the_backup_cannot_be_read_at_apply(api, planned, apply, engine,
                                                                sim):
    """Nothing is concluded from a target that does not answer: the plan stays ready."""
    engine.down = True
    assert apply(planned["id"], 503)["title"] == "Backup could not be read"
    assert api.get(f"/api/v1/plans/{planned['id']}", headers=VIEWER).get_json()[
        "status"] == "ready"
    assert stack_of(api)["status"] == "active" and restores(api)["restores"] == []
    engine.down = False
    apply(planned["id"])
    finished(api, sim, planned)


def test_a_target_that_stops_answering_fails_the_import_and_stops_nothing(
        api, planned, apply, ask, engine, sim, monkeypatch):
    answered = []

    def once(target, stack, key):
        """It answers the read that checks the plan, and then no more."""
        engine.down = bool(answered)
        answered.append(True)
        return engine.engine(target, stack, key)
    with monkeypatch.context() as patched:
        patched.setattr(backups, "repository", once)
        first = operation(api, apply(planned["id"])["id"])
    assert first["status"] == "failed" and "did not answer" in first["error"]
    assert of_restore(sim) == {} and sim.instance("shop-db")["status"] == "Running"
    unfinished(api, planned, "failed", "active")
    engine.down = False
    carry_on(api, ask, apply, planned, sim, imports=True)


def test_a_target_that_stops_answering_during_a_volume_is_what_the_import_says(
        api, planned, apply, ask, engine, sim, monkeypatch):
    """Nothing comes of the volume and the archive is therefore short, but the engine says why
    only as it ends: its reason is the step's, and not that the archive is wrong."""
    whole = MemoryEngine.read

    @contextmanager
    def read(self, stored, name, timeout):
        """It gives the description, and stops answering at the volume."""
        engine.down = name.endswith(".tar")
        with whole(self, stored, name, timeout) as stream:
            yield stream
    with monkeypatch.context() as patched:
        patched.setattr(MemoryEngine, "read", read)
        first = operation(api, apply(planned["id"])["id"])
    assert first["status"] == "failed" and steps(first) == [("import-volume", "failed")]
    assert "did not answer" in first["error"] and "archive" not in first["error"]
    assert "description" not in first["error"]
    assert of_restore(sim) == {} and sim.instance("shop-db")["status"] == "Running"
    unfinished(api, planned, "failed", "active")
    engine.down = False
    carry_on(api, ask, apply, planned, sim, imports=True)


def test_nothing_of_a_backup_is_read_while_its_secrets_cannot_be_hidden(
        api, backed, put, ask, apply, engine, sim, stacks_app, monkeypatch):
    """The operation reads the description first, for the values an error has to hide. When
    that read fails, an import that went on could store one of them in what Incus answers."""
    put(COPY, name="copy")
    theirs = password(stacks_app)
    planned = ask("copy", backup=backed["id"], volumes=MAP)
    sim.fail_import = f"tar: {theirs}"
    asked = []

    def flaky(target, stack, key):
        """It answers the read that checks the plan, not the next one, and then again."""
        engine.down = len(asked) == 1
        asked.append(True)
        return engine.engine(target, stack, key)
    monkeypatch.setattr(backups, "repository", flaky)
    first = operation(api, apply(planned["id"])["id"])
    assert first["status"] == "failed" and steps(first) == [("import-volume", "failed")]
    assert "the backup's description could not be read" in first["steps"][0]["detail"]
    assert not [r for r in sim.requests if r.method == "POST"
                and r.url.path.endswith("/volumes/custom")]
    assert theirs not in json.dumps([first, restores(api, "copy")])


@pytest.mark.parametrize("spoil", [
    lambda whole: whole[:100_000] + bytes([whole[100_000] ^ 1]) + whole[100_001:],
    lambda whole: whole[:4096]], ids=["one byte flipped", "cut at 4096"])
def test_an_archive_that_is_not_the_one_stored_never_ends_the_request(api, planned, apply, sim,
                                                                      engine, spoil):
    """The engine ended well, so only the count and the hash taken with the backup say it."""
    engine.spoil = spoil
    first = operation(api, apply(planned["id"])["id"])
    assert first["status"] == "failed" and steps(first) == [("import-volume", "failed")]
    assert "Incus was left nothing" in first["steps"][0]["detail"]
    assert not [o for o in sim.operations.values() if o["description"] == IMPORTING]
    assert of_restore(sim) == {} and sim.instance("shop-db")["status"] == "Running"


# -- operations and queues ------------------------------------------------------------------------

def test_the_import_is_long_work_and_the_swap_is_not(api, planned, apply, held, stacks_app, sim):
    first = apply(planned["id"])
    assert first["kind"] == "restore-import" and first["status"] == "pending"
    assert stack_of(api)["status"] == "restoring"
    with stacks_app.app_context():
        assert runner.resume_abandoned(("operations",)) == []
        assert runner.resume_abandoned(("long",)) == [first["id"]]
    assert run(stacks_app, first["id"]) == "completed"
    # The swap exists as soon as the import is done, and waits for the other worker.
    second = operation(api, first["id"])["next"]
    assert held[-1] == second and operation(api, second)["status"] == "pending"
    assert stack_of(api)["status"] == "restoring"
    assert sim.instance("shop-db")["status"] == "Running"
    with stacks_app.app_context():
        assert runner.resume_abandoned(("operations",)) == [second]
    assert run(stacks_app, second) == "completed"
    with stacks_app.app_context():
        assert runner.resume_abandoned(("operations", "long")) == []
    finished(api, sim, planned)


def test_a_swap_its_import_never_queued_is_handed_over_by_the_next_long_worker(
        api, planned, apply, held, stacks_app, sim):
    """The long worker died once the import's end was written and before it queued the swap,
    and the other queue's worker has no reason to start again."""
    first = apply(planned["id"])
    assert run(stacks_app, first["id"]) == "completed"
    second = operation(api, first["id"])["next"]
    del held[:]                             # the queueing that never happened
    with stacks_app.app_context():
        # Only what a long operation handed over as it completed.
        imported = db.session.get(Operation, first["id"])
        for status, kind in (("failed", "restore-import"), ("completed", "restore-clear")):
            imported.status, imported.kind = status, kind
            db.session.commit()
            assert runner.resume_abandoned(["long"]) == []
        imported.status, imported.kind = "completed", "restore-import"
        db.session.commit()
        assert runner.resume_abandoned(["long"]) == [second]
    assert held == [second]
    assert run(stacks_app, second) == "completed"
    with stacks_app.app_context():
        assert runner.resume_abandoned(["long"]) == []
    finished(api, sim, planned)


def test_an_open_restore_holds_the_stack(api, backed, planned, ask, apply, plan, take, held,
                                         stacks_app):
    applying, deleting = plan()["id"], plan(kind="delete")["id"]
    another = ask(backup=backed["id"], volumes={"pgdata": "pgdata"})
    first = apply(planned["id"])
    for refused in (apply(applying, 409), apply(deleting, 409), apply(another["id"], 409),
                    take(409)):
        assert refused["title"] == "An operation is open" and refused["operation"] == first["id"]
    assert ask(expect=409, **{"continue": planned["id"]})["title"] == "Nothing to continue"
    clearing = api.post(f"/api/v1/stacks/shop/restores/{planned['id']}/delete-plans",
                        headers=OPERATOR)
    assert clearing.status_code == 409 and clearing.get_json()["title"] == "An operation is open"
    busy = api.delete("/api/v1/backups/targets/nas", headers=ADMIN)
    assert busy.status_code == 409 and busy.get_json()["operation"] == first["id"]
    options = api.get(f"/api/v1/backups/{backed['id']}/restore-options", headers=VIEWER)
    assert options.get_json()["targets"][0]["open_operation"] == first["id"]
    (listed,) = restores(api)["restores"]
    assert listed["status"] == "running" and not listed["continuable"]
    assert not listed["discardable"]


def test_a_worker_that_died_while_incus_unpacked_waits_for_the_same_import(
        api, planned, apply, held, stacks_app, sim):
    first = apply(planned["id"])
    sim.hold.add(IMPORTING)
    assert run(stacks_app, first["id"]) == "unknown"
    with stacks_app.app_context():
        step = db.session.execute(db.select(OperationStep).filter_by(
            operation_id=first["id"])).scalar_one()
        recorded = step.incus_operation
        # The worker died: the step is as it was while it waited.
        step.status = "running"
        db.session.get(Operation, first["id"]).status = "running"
        db.session.get(Restore, planned["id"]).status = "running"
        db.session.commit()
    sim.hold.clear()
    sim.operations[recorded.rsplit("/", 1)[-1]]["status"] = "Success"
    imports = len([r for r in sim.requests if r.url.path.endswith("/volumes/custom")])
    assert run(stacks_app, first["id"]) == "completed"
    assert len([r for r in sim.requests if r.url.path.endswith("/volumes/custom")]) == imports
    assert run(stacks_app, held[-1]) == "completed"
    finished(api, sim, planned)


class _Died(BaseException):
    """The worker's process is gone: nothing more is written."""


def test_an_import_incus_accepted_and_nobody_recorded_is_found_and_waited_for(
        api, planned, apply, held, stacks_app, sim, monkeypatch):
    """The worker died between Incus's answer and the record of its operation. An import
    cannot be cancelled, so the volume under it is not deleted while it runs."""
    first = apply(planned["id"])
    sim.hold.add(IMPORTING)

    def dies(self, operation, timeout=None):
        raise _Died
    with monkeypatch.context() as patched:
        patched.setattr(dispatcher.StepContext, "wait", dies)
        with stacks_app.app_context(), pytest.raises(_Died):
            restore.run_operation(first["id"])

    def step():
        with stacks_app.app_context():
            found = db.session.execute(db.select(OperationStep).filter_by(
                operation_id=first["id"])).scalar_one()
            return found.status, found.incus_operation
    assert step() == ("running", None)
    (asked,) = [o for o in sim.operations.values() if o["description"] == IMPORTING]
    incoming = planned["volumes"][0]["incoming"]

    # Resumed while Incus still unpacks: the import is found by the volume it names.
    assert run(stacks_app, first["id"]) == "unknown"
    assert step() == ("unknown", f"/1.0/operations/{asked['id']}")
    assert volume(sim, incoming) is not None
    # The same again, and this time the import ends while it is waited for.
    with stacks_app.app_context():
        db.session.execute(db.update(OperationStep).filter_by(operation_id=first["id"]).values(
            status="running", incus_operation=None))
        db.session.get(Operation, first["id"]).status = "running"
        db.session.get(Restore, planned["id"]).status = "running"
        db.session.commit()
    sim.end_on_wait.add(IMPORTING)
    assert run(stacks_app, first["id"]) == "completed"
    assert step() == ("succeeded", f"/1.0/operations/{asked['id']}")
    assert run(stacks_app, held[-1]) == "completed"
    assert len([r for r in sim.requests if r.method == "POST"
                and r.url.path.endswith("/volumes/custom")]) == 1
    assert not [r for r in sim.requests if r.method == "DELETE" and incoming in r.url.path]
    finished(api, sim, planned)


def test_a_worker_that_died_after_noting_the_import_does_not_import_again(
        api, planned, apply, held, stacks_app, sim):
    """The volume was noted as imported, and the step's own end was never written. By then the
    Incus operation is gone, and nothing but that note vouches for the volume."""
    first = apply(planned["id"])
    assert run(stacks_app, first["id"]) == "completed"
    with stacks_app.app_context():
        step = db.session.execute(db.select(OperationStep).filter_by(
            operation_id=first["id"])).scalar_one()
        step.status = "running"
        db.session.get(Operation, first["id"]).status = "running"
        following = db.session.get(Operation, held[-1])
        db.session.execute(db.delete(OperationStep).filter_by(operation_id=following.id))
        db.session.delete(following)
        db.session.commit()
    sim.operations.clear()
    before = len(sim.requests)
    assert run(stacks_app, first["id"]) == "completed"
    assert {r.method for r in sim.requests[before:]} <= {"GET"}
    assert volume(sim, planned["volumes"][0]["incoming"])["data"] == DATA
    assert run(stacks_app, held[-1]) == "completed"
    finished(api, sim, planned)


# -- what a cut leaves, and how it continues ------------------------------------------------------

def unfinished(api, planned, status, stack_status):
    """The restore stopped: it is listed so, and the stack says what happened to it."""
    (listed,) = restores(api)["restores"]
    assert listed["status"] == status and listed["continuable"] is True and listed["error"]
    assert stack_of(api)["status"] == stack_status
    return listed


def carry_on(api, ask, apply, planned, sim, imports=False):
    """A plan that continues the restore, applied to its end."""
    again = ask(**{"continue": planned["id"]})
    assert again["restore"] == again["continues"] == planned["id"] != again["id"]
    assert again["volumes"][0]["imported"] is not imports
    assert ("import-volume" in [a["action"] for a in again["actions"]]) is imports
    # With everything imported there is nothing to spool, and nothing to accept.
    assert (again["spool"]["needed"] > 0) is imports is again["spool"]["accepted"]
    first = operation(api, apply(again["id"])["id"])
    assert first["kind"] == ("restore-import" if imports else "restore")
    last = operation(api, first["next"]) if imports else first
    assert (first["status"], last["status"]) == ("completed", "completed"), (first, last)
    finished(api, sim, planned)
    return again


def test_a_damaged_backup_fails_the_import_and_stops_nothing(api, restic, planned, apply, ask,
                                                             sim, server):
    pack = max((p for p in server.root.rglob("*") if p.is_file()
                and p.parent.parent.name == "data"), key=lambda p: p.stat().st_size)
    whole = pack.read_bytes()
    pack.write_bytes(whole[:1000] + bytes([whole[1000] ^ 1]) + whole[1001:])
    first = operation(api, apply(planned["id"])["id"])
    assert first["status"] == "failed" and first["next"] is None
    assert steps(first) == [("import-volume", "failed")]
    assert "Incus was left nothing" in first["steps"][0]["detail"]
    # Nothing of the stack changed: no volume of the restore, every service running.
    assert of_restore(sim) == {} and volume(sim, "shop-pgdata")["data"] == OLD
    assert {i["status"] for i in sim.instances.values()} == {"Running"}
    listed = unfinished(api, planned, "failed", "active")
    assert listed["discardable"] is False and listed["volumes"][0]["incoming"] is None

    pack.write_bytes(whole)
    carry_on(api, ask, apply, planned, sim, imports=True)


def test_an_import_incus_fails_leaves_nothing_and_is_tried_again(api, planned, apply, ask, sim):
    sim.fail_import = "Create custom volume from backup: Disk quota exceeded"
    first = operation(api, apply(planned["id"])["id"])
    assert first["status"] == "failed" and "Disk quota exceeded" in first["error"]
    assert of_restore(sim) == {}
    unfinished(api, planned, "failed", "active")
    sim.fail_import = None
    carry_on(api, ask, apply, planned, sim, imports=True)


def test_a_half_made_volume_is_not_deleted_until_a_plan_says_so(api, backed, planned, apply,
                                                               ask, sim):
    """Incus died while it unpacked: the volume is listed, and nothing says it is whole."""
    sim.half_import = True
    first = operation(api, apply(planned["id"])["id"])
    assert first["status"] == "unknown" and first["next"] is None
    incoming = planned["volumes"][0]["incoming"]
    assert len(volume(sim, incoming)["data"]) == len(DATA) // 2       # left as it was found
    listed = unfinished(api, planned, "unknown", "active")
    assert listed["volumes"][0]["incoming"]["name"] == incoming
    assert sim.instance("shop-db")["status"] == "Running"

    # Until it is continued or discarded, the stack takes neither an apply nor another restore.
    assert "did not finish" in ask(expect=409, backup=backed["id"],
                                   volumes={"pgdata": "pgdata"})["problems"][0]
    again = ask(**{"continue": planned["id"]})
    (importing,) = [a for a in again["actions"] if a["action"] == "import-volume"]
    assert importing["params"]["waits"].startswith("/1.0/operations/")
    assert len(volume(sim, incoming)["data"]) == len(DATA) // 2       # a plan deletes nothing
    carry_on(api, ask, apply, planned, sim, imports=True)


def test_an_import_whose_end_was_not_seen_is_looked_at_again(api, planned, apply, ask, sim):
    """Its Incus operation was gone when the worker asked; the plan that continues finds it."""
    sim.vanish.add(IMPORTING)
    first = operation(api, apply(planned["id"])["id"])
    assert first["status"] == "unknown"
    unfinished(api, planned, "unknown", "active")
    sim.vanish.clear()
    imports = len([r for r in sim.requests if r.url.path.endswith("/volumes/custom")])
    again = ask(**{"continue": planned["id"]})
    first = operation(api, apply(again["id"])["id"])
    assert first["kind"] == "restore-import" and first["status"] == "completed"
    assert "imported" in first["steps"][0]["detail"]
    assert len([r for r in sim.requests if r.url.path.endswith("/volumes/custom")]) == imports
    finished(api, sim, planned)


def test_an_import_that_still_runs_is_never_deleted(api, planned, apply, ask, sim):
    sim.hold.add(IMPORTING)
    assert operation(api, apply(planned["id"])["id"])["status"] == "unknown"
    incoming = planned["volumes"][0]["incoming"]
    for _ in range(2):
        again = ask(**{"continue": planned["id"]})
        assert operation(api, apply(again["id"])["id"])["status"] == "unknown"
        assert volume(sim, incoming)["data"] == DATA
    assert not [r for r in sim.requests if r.method == "DELETE" and incoming in r.url.path]


def _importing(sim, name):
    """An import of this volume that Incus runs now, as one whose record was lost."""
    sim.operations["lost"] = {
        "id": "lost", "class": "task", "description": IMPORTING, "status": "Running", "err": "",
        "metadata": {}, "may_cancel": False, "location": "node01", "project": "default",
        "resources": {"storage_volumes": [f"/1.0/storage-pools/corral/volumes/custom/{name}"]}}


def test_what_incus_still_imports_is_not_offered_for_deletion(api, planned, apply, sim):
    """Incus would hold the delete until the import ended, and then make it (lab, 2026-12-23)."""
    sim.hold.add(IMPORTING)
    assert operation(api, apply(planned["id"])["id"])["status"] == "unknown"
    incoming = planned["volumes"][0]["incoming"]
    (listed,) = restores(api)["restores"]
    assert listed["discardable"] is False and listed["volumes"][0]["incoming"]["name"] == incoming
    refused = clear(api, planned["id"], 409)
    assert refused["title"] == "Plan refused"
    assert refused["problems"] == [f"Incus is still importing volume {incoming}: nothing is "
                                   f"deleted under a running import. Wait for it to end."]
    # Once it has ended, whatever its end, the volume is the restore's to discard.
    (running,) = [o for o in sim.operations.values() if o["description"] == IMPORTING]
    running["status"] = "Success"
    assert restores(api)["restores"][0]["discardable"] is True
    done = apply(clear(api, planned["id"])["id"])
    assert operation(api, done["id"])["status"] == "completed" and of_restore(sim) == {}


def test_a_stack_is_deleted_while_one_of_its_volumes_is_still_imported(api, planned, apply, plan,
                                                                       sim):
    """The delete of that volume answers once its import has ended, and then it is gone."""
    sim.hold.add(IMPORTING)
    assert operation(api, apply(planned["id"])["id"])["status"] == "unknown"
    incoming = planned["volumes"][0]["incoming"]
    document = plan(kind="delete")
    assert {a["target"] for a in document["actions"] if a["action"] == "delete-volume"} == {
        "shop-pgdata", incoming}
    assert operation(api, apply(document["id"])["id"])["status"] == "completed"
    assert sim.volumes == {} and sim.instances == {}
    (imported,) = [o for o in sim.operations.values() if o["description"] == IMPORTING]
    assert imported["status"] == "Success"
    assert api.get("/api/v1/stacks/shop", headers=VIEWER).status_code == 404


def test_a_stack_whose_delete_was_not_answered_is_deleted_by_the_next_plan(api, planned, apply,
                                                                           plan, sim):
    """The import outlived corral's wait for the delete. Nothing is concluded from that."""
    sim.hold.add(IMPORTING)
    assert operation(api, apply(planned["id"])["id"])["status"] == "unknown"
    volumes = [a["target"] for a in plan(kind="delete")["actions"]
               if a["action"] == "delete-volume"]
    sim.lose_answer["delete"] = volumes.index(planned["volumes"][0]["incoming"]) + 1
    first = operation(api, apply(plan(kind="delete")["id"])["id"])
    assert first["status"] == "unknown"
    assert ("delete-volume", "unknown") in steps(first) and steps(first)[-1][1] == "skipped"
    assert api.get("/api/v1/stacks/shop", headers=VIEWER).status_code == 200
    again = operation(api, apply(plan(kind="delete")["id"])["id"])
    assert again["status"] == "completed" and sim.volumes == {}


def test_a_clear_step_deletes_nothing_under_an_import_that_runs(api, planned, apply, held, sim,
                                                               stacks_app):
    """The plan saw none. The step asks again, because a delete would wait and then be made."""
    first = apply(planned["id"])
    assert run(stacks_app, first["id"]) == "completed"
    sim.hold.add("Stopping instance")
    assert run(stacks_app, held[-1]) == "unknown"
    sim.hold.clear()
    incoming = planned["volumes"][0]["incoming"]
    done = apply(clear(api, planned["id"])["id"])
    _importing(sim, incoming)
    assert run(stacks_app, done["id"]) == "failed"
    (step,) = operation(api, done["id"])["steps"]
    assert f"Incus is still importing volume {incoming}" in step["detail"]
    assert volume(sim, incoming)["data"] == DATA
    assert not [r for r in sim.requests if r.method == "DELETE" and incoming in r.url.path]


def test_an_import_that_ended_well_and_left_no_volume_is_made_again(api, planned, apply, ask,
                                                                   sim):
    """A delete sent while Incus imported waited for it, and was then made (lab, 2026-12-23):
    the operation says Success and the volume is gone."""
    sim.hold.add(IMPORTING)
    assert operation(api, apply(planned["id"])["id"])["status"] == "unknown"
    sim.hold.clear()
    (ended,) = [o for o in sim.operations.values() if o["description"] == IMPORTING]
    ended["status"] = "Success"
    del sim.volumes[("default", "corral", planned["volumes"][0]["incoming"])]
    again = ask(**{"continue": planned["id"]})
    assert again["actions"][0]["params"]["waits"] == f"/1.0/operations/{ended['id']}"
    first = operation(api, apply(again["id"])["id"])
    assert first["status"] == "completed", first
    assert len([r for r in sim.requests if r.method == "POST"
                and r.url.path.endswith("/volumes/custom")]) == 2
    assert operation(api, first["next"])["status"] == "completed"
    finished(api, sim, planned)


def test_an_import_nobody_recorded_that_fails_is_made_again(api, planned, apply, held,
                                                            stacks_app, sim, monkeypatch):
    """Incus removes the volume of a failed import, so there is nothing to delete first."""
    first = apply(planned["id"])
    sim.hold.add(IMPORTING)

    def dies(self, operation, timeout=None):
        raise _Died
    with monkeypatch.context() as patched:
        patched.setattr(dispatcher.StepContext, "wait", dies)
        with stacks_app.app_context(), pytest.raises(_Died):
            restore.run_operation(first["id"])
    sim.hold.clear()
    sim.fail_on_wait[IMPORTING] = "Create custom volume from backup: Disk quota exceeded"
    incoming = planned["volumes"][0]["incoming"]
    assert volume(sim, incoming) is not None
    assert run(stacks_app, first["id"]) == "completed", operation(api, first["id"])
    assert len([r for r in sim.requests if r.method == "POST"
                and r.url.path.endswith("/volumes/custom")]) == 2
    assert not [r for r in sim.requests if r.method == "DELETE" and incoming in r.url.path]
    assert run(stacks_app, held[-1]) == "completed"
    finished(api, sim, planned)


def test_an_import_deletes_at_its_name_only_what_its_restore_imported(api, planned, apply, held,
                                                                     sim, stacks_app):
    """A volume of the stack came to hold the name between the plan's apply and the step."""
    first = apply(planned["id"])
    incoming = planned["volumes"][0]["incoming"]
    stack = volume(sim, "shop-pgdata")["config"][STACK_KEY]
    sim.volumes[("default", "corral", incoming)] = {
        "config": {STACK_KEY: stack, VOLUME_KEY: "other"}, "data": b"not this restore's"}
    assert run(stacks_app, first["id"]) == "failed"
    (step,) = operation(api, first["id"])["steps"]
    assert "refused by the ownership guard" in step["detail"]
    assert "was not imported by restore" in step["detail"]
    assert volume(sim, incoming)["data"] == b"not this restore's"


@pytest.mark.parametrize("cut, why", [
    ({"rename": 1}, "began to swap it and did not finish"),
    ({"rename": 2}, "began to swap it and did not finish"),
    ({"retag": 1}, "began to swap it and did not finish"),
    ({"retag": 2}, "has not recorded volume pgdata as in place")])
def test_a_swap_cut_after_any_of_its_writes_is_continued_to_the_end(
        api, backed, planned, apply, ask, plan, sim, cut, why):
    """Each write was done and its answer lost, which leaves one row of the swap's table."""
    sim.lose_answer.update(cut)
    first = operation(api, apply(planned["id"])["id"])
    second = operation(api, first["next"])
    assert second["status"] == "unknown" and "the outcome is unknown" in second["error"]
    listed = unfinished(api, planned, "unknown", "unknown")
    assert sim.instance("shop-db")["status"] == "Stopped"
    assert sim.instance("shop-web")["status"] == "Running"
    # The stack's data is under another name, or nothing vouches for the swap's last write:
    # nothing of this restore may be deleted now.
    assert listed["discardable"] is False
    clearing = api.post(f"/api/v1/stacks/shop/restores/{planned['id']}/delete-plans",
                        headers=OPERATOR)
    assert clearing.status_code == 409 and clearing.get_json()["title"] == "Plan refused"
    assert why in clearing.get_json()["problems"][0]
    if cut == {"retag": 2}:
        # The last write was made: every key is the stack's and the device names its volume,
        # so an apply plan is right again, and owes only the start.
        assert sim.instance("shop-db")["devices"]["vol-pgdata"]["source"] == "shop-pgdata"
        assert [a["action"] for a in plan()["actions"]] == ["start-instance", "probe-ready"]
    else:
        refused = plan(expect=409)
        assert refused["title"] == "Plan refused"
        assert f"restore {planned['id']} did not finish" in refused["problems"][0]
        refused = ask(expect=409, backup=backed["id"], volumes={"pgdata": "pgdata"})
        assert refused["title"] == "Plan refused"
    options = api.get(f"/api/v1/backups/{backed['id']}/restore-options", headers=VIEWER)
    assert options.get_json()["targets"][0]["unfinished_restore"] == planned["id"]
    again = carry_on(api, ask, apply, planned, sim)
    assert again["services"] == [{"service": "db", "instance": "shop-db", "status": "Stopped",
                                  "stop": False, "start": True, "probe": "exec"}]
    options = api.get(f"/api/v1/backups/{backed['id']}/restore-options", headers=VIEWER)
    assert options.get_json()["targets"][0]["unfinished_restore"] is None


def test_a_stop_that_did_not_end_leaves_the_volumes_alone(api, planned, apply, ask, sim):
    sim.hold.add("Stopping instance")
    second = operation(api, operation(api, apply(planned["id"])["id"])["next"])
    assert second["status"] == "unknown"
    assert steps(second)[:2] == [("stop-instance", "unknown"), ("keep-volume", "skipped")]
    assert volume(sim, "shop-pgdata")["data"] == OLD
    assert unfinished(api, planned, "unknown", "unknown")["discardable"] is True
    sim.hold.clear()
    carry_on(api, ask, apply, planned, sim)


def test_a_start_that_did_not_end_is_tried_again(api, planned, apply, ask, sim):
    sim.hold.add("Starting instance")
    second = operation(api, operation(api, apply(planned["id"])["id"])["next"])
    assert second["status"] == "unknown" and sim.instance("shop-db")["status"] == "Stopped"
    assert volume(sim, "shop-pgdata")["data"] == DATA        # the restore is in place
    unfinished(api, planned, "unknown", "unknown")
    sim.hold.clear()
    again = carry_on(api, ask, apply, planned, sim)
    assert [a["action"] for a in again["actions"]] == [
        "keep-volume", "place-volume", "point-devices", "mark-placed", "start-instance",
        "probe-ready"]


def test_a_service_that_does_not_come_up_fails_the_restore_in_place(api, planned, apply, ask,
                                                                    sim, plan):
    sim.exec_returns["shop-db"] = [1]
    second = operation(api, operation(api, apply(planned["id"])["id"])["next"])
    assert second["status"] == "failed" and steps(second)[-1] == ("probe-ready", "failed")
    unfinished(api, planned, "failed", "failed")
    assert volume(sim, "shop-pgdata")["data"] == DATA and sim.instance(
        "shop-db")["status"] == "Running"
    sim.exec_returns.clear()
    # An ordinary apply plan runs the probe again; so does the plan that continues.
    assert [a["action"] for a in plan()["actions"]] == ["probe-ready"]
    again = carry_on(api, ask, apply, planned, sim)
    assert [a["action"] for a in again["actions"]] == ["keep-volume", "place-volume",
                                                       "point-devices", "mark-placed",
                                                       "probe-ready"]
    assert again["services"][0] == {"service": "db", "instance": "shop-db", "status": "Running",
                                    "stop": False, "start": False, "probe": "exec"}


def test_a_swap_that_fails_at_a_device_holds_the_stack_until_it_is_continued(
        api, planned, apply, ask, plan, sim):
    """The restored volume has the stack's name and the instance still mounts what was kept: an
    apply plan would start it there."""
    sim.fail_update["shop-db"] = "Failed to update device"
    second = operation(api, operation(api, apply(planned["id"])["id"])["next"])
    assert second["status"] == "failed"
    assert steps(second)[3:5] == [("point-devices", "failed"), ("mark-placed", "skipped")]
    (entry,) = planned["volumes"]
    assert sim.instance("shop-db")["devices"]["vol-pgdata"]["source"] == entry["kept"]
    assert volume(sim, entry["name"])["config"][RESTORE_KEY] == planned["id"]
    unfinished(api, planned, "failed", "failed")
    refused = plan(expect=409)
    assert refused["title"] == "Plan refused"
    assert f"restore {planned['id']} did not finish" in refused["problems"][0]
    sim.fail_update.clear()
    carry_on(api, ask, apply, planned, sim)
    assert plan()["actions"] == []


def test_into_a_new_stack_a_swap_that_fails_at_the_secrets_holds_it_until_it_is_continued(
        api, backed, put, ask, apply, plan, sim, engine, stacks_app, monkeypatch):
    """The backup's data has the stack's name and the stack still has its own password: an
    apply would start the database on that data with a password it was not made with."""
    put(COPY, name="copy")
    planned = ask("copy", backup=backed["id"], volumes={"pgdata": "pgdata"})
    queued = []
    with monkeypatch.context() as patched:
        patched.setattr(runner, "queue", lambda operation: queued.append(operation.id))
        first = apply(planned["id"])
        assert run(stacks_app, first["id"]) == "completed"
        engine.down = True                  # the target is gone once the volume is imported
        assert run(stacks_app, queued[-1]) == "failed"
    engine.down = False
    assert steps(operation(api, queued[-1])) == [
        ("place-volume", "succeeded"), ("set-secrets", "failed"), ("mark-placed", "skipped")]
    assert volume(sim, "copy-pgdata")["data"] == DATA
    assert password(stacks_app, "copy") != password(stacks_app)
    refused = plan("copy", expect=409)
    assert refused["title"] == "Plan refused"
    assert f"restore {planned['id']} did not finish" in refused["problems"][0]
    # Nor is it discarded from here: the volume has the stack's name.
    assert "began to swap it" in clear(api, planned["id"], 409, name="copy")["problems"][0]

    again = ask("copy", **{"continue": planned["id"]})
    assert [a["action"] for a in again["actions"]] == ["place-volume", "set-secrets",
                                                       "mark-placed"]
    assert operation(api, apply(again["id"])["id"])["status"] == "completed"
    assert VOLUME_KEY in volume(sim, "copy-pgdata")["config"] and of_restore(sim) == {}
    apply(plan("copy")["id"])
    assert sim.instance("copy-db")["config"]["environment.POSTGRES_PASSWORD"] == password(
        stacks_app)
    assert sim.instance("copy-db")["devices"]["vol-pgdata"]["source"] == "copy-pgdata"


def test_a_swap_whose_secrets_are_set_is_finished_without_the_backup(
        api, backed, put, ask, apply, plan, sim, engine, stacks_app):
    """Only the last write is left, and the target does not answer."""
    put(COPY, name="copy")
    planned = ask("copy", backup=backed["id"], volumes=MAP)
    sim.lose_answer["retag"] = 1            # mark-placed: made, and its answer lost
    second = operation(api, operation(api, apply(planned["id"])["id"])["next"])
    assert steps(second) == [("place-volume", "succeeded"), ("set-secrets", "succeeded"),
                             ("mark-placed", "unknown")]
    assert password(stacks_app, "copy") == password(stacks_app)
    engine.down = True
    again = ask("copy", **{"continue": planned["id"]})
    assert again["secrets"] == [{"name": "db-password", "state": "same"}]
    assert [a["action"] for a in again["actions"]] == ["place-volume", "mark-placed"]
    assert operation(api, apply(again["id"])["id"])["status"] == "completed"
    assert VOLUME_KEY in volume(sim, "copy-pgdata")["config"]


def test_a_secret_changed_since_the_restore_set_it_is_read_from_the_backup_again(
        api, backed, put, ask, apply, sim, engine, stacks_app):
    put(COPY, name="copy")
    planned = ask("copy", backup=backed["id"], volumes=MAP)
    sim.lose_answer["retag"] = 1
    apply(planned["id"])
    set_password(stacks_app, "copy", "set by hand since")
    again = ask("copy", **{"continue": planned["id"]})
    assert again["secrets"] == [{"name": "db-password", "state": "set"}]
    assert "set-secrets" in [a["action"] for a in again["actions"]]
    engine.down = True
    assert ask("copy", 503, **{"continue": planned["id"]})["title"] == "Backup could not be read"


def test_a_restore_that_failed_in_place_is_continued_without_what_it_kept(api, planned, apply,
                                                                          ask, sim):
    """Its volume is recorded as in place, so nothing is asked of Incus about the swap again."""
    sim.exec_returns["shop-db"] = [1]
    apply(planned["id"])
    sim.exec_returns.clear()
    assert unfinished(api, planned, "failed", "failed")["discardable"] is True
    done = apply(clear(api, planned["id"])["id"])
    assert operation(api, done["id"])["status"] == "completed" and of_restore(sim) == {}
    assert restores(api)["restores"][0]["continuable"] is True
    again = ask(**{"continue": planned["id"]})
    last = operation(api, apply(again["id"])["id"])
    assert last["kind"] == "restore" and last["status"] == "completed", last
    assert volume(sim, "shop-pgdata")["data"] == DATA and of_restore(sim) == {}
    (listed,) = restores(api)["restores"]
    assert listed["status"] == "completed" and stack_of(api)["status"] == "active"


def test_only_a_stacks_latest_restore_is_continued(api, backed, planned, apply, ask, sim):
    """Continuing an older one would put its backup over what the later one put in place."""
    sim.exec_returns["shop-db"] = [1]
    apply(planned["id"])
    sim.exec_returns.clear()
    unfinished(api, planned, "failed", "failed")
    later = ask(backup=backed["id"], volumes={"pgdata": "pgdata"})
    first = operation(api, apply(later["id"])["id"])
    assert operation(api, first["next"])["status"] == "completed"
    newer, older = restores(api)["restores"]
    assert (newer["id"], newer["status"]) == (later["id"], "completed")
    assert (older["id"], older["status"]) == (planned["id"], "failed")
    assert older["continuable"] is False and older["discardable"] is True
    refused = ask(expect=409, **{"continue": planned["id"]})
    assert refused["title"] == "Nothing to continue" and later["id"] in refused["detail"]
    # What it kept is still deleted through its plan, and the later restore's stays.
    done = apply(clear(api, planned["id"])["id"])
    assert operation(api, done["id"])["status"] == "completed"
    assert volume(sim, planned["volumes"][0]["kept"]) is None
    assert volume(sim, later["volumes"][0]["kept"]) is not None


def test_what_an_older_restore_kept_does_not_wait_for_it_to_be_continued(api, backed, planned,
                                                                         apply, ask, sim):
    """The answer of its last write was lost, and a later restore replaced what it had put in
    place. It is never continued, so its kept volume cannot wait for that."""
    sim.lose_answer["retag"] = 2
    apply(planned["id"])
    assert clear(api, planned["id"], 409)["title"] == "Plan refused"
    later = ask(backup=backed["id"], volumes={"pgdata": "pgdata"})
    first = operation(api, apply(later["id"])["id"])
    assert operation(api, first["next"])["status"] == "completed"
    finished(api, sim, later, old=DATA)
    older = restores(api)["restores"][1]
    assert older["id"] == planned["id"] and older["status"] == "unknown"
    assert older["continuable"] is False and older["discardable"] is True
    options = api.get(f"/api/v1/backups/{backed['id']}/restore-options", headers=VIEWER)
    assert options.get_json()["targets"][0]["unfinished_restore"] is None
    done = apply(clear(api, planned["id"])["id"])
    assert operation(api, done["id"])["status"] == "completed"
    assert volume(sim, planned["volumes"][0]["kept"]) is None


def test_a_new_restore_starts_what_an_earlier_one_stopped(api, backed, planned, apply, ask, sim):
    """The earlier restore is never continued once this one is applied, so nobody else would
    start the service it stopped."""
    sim.lose_answer["retag"] = 2            # its last write was made, and the answer lost
    apply(planned["id"])
    assert sim.instance("shop-db")["status"] == "Stopped"
    later = ask(backup=backed["id"], volumes=MAP)
    assert later["services"] == [{"service": "db", "instance": "shop-db", "status": "Stopped",
                                  "stop": False, "start": True, "probe": "exec"}]
    assert [a["action"] for a in later["actions"]][-2:] == ["start-instance", "probe-ready"]
    first = operation(api, apply(later["id"])["id"])
    assert operation(api, first["next"])["status"] == "completed"
    finished(api, sim, later, old=DATA)


def test_what_a_restore_stopped_is_owed_until_an_operation_starts_it(api, backed, planned, apply,
                                                                    ask, sim):
    """Through a later restore that never got to its swap, and no further."""
    sim.hold.add("Stopping instance")
    apply(planned["id"])                    # nobody knows whether the stop was made
    sim.hold.clear()
    sim.instance("shop-db")["status"] = "Stopped"
    apply(clear(api, planned["id"])["id"])
    later = ask(backup=backed["id"], volumes=MAP)
    assert later["services"][0]["start"] is True
    sim.fail_import = "Create custom volume from backup: no room"
    apply(later["id"])
    sim.fail_import = None
    # The later restore stopped nothing itself, and still owes the start.
    again = ask(**{"continue": later["id"]})
    assert again["services"] == [{"service": "db", "instance": "shop-db", "status": "Stopped",
                                  "stop": False, "start": True, "probe": "exec"}]
    first = operation(api, apply(again["id"])["id"])
    assert operation(api, first["next"])["status"] == "completed"
    finished(api, sim, later)
    # Started since, it is owed nothing: stopped by hand, it is left as it was found.
    sim.instance("shop-db")["status"] = "Stopped"
    third = ask(backup=backed["id"], volumes=MAP)
    assert third["services"] == [{"service": "db", "instance": "shop-db", "status": "Stopped",
                                  "stop": False, "start": False, "probe": None}]


def test_what_an_earlier_restore_kept_is_deleted_while_a_later_one_is_unfinished(
        api, backed, planned, apply, ask, sim):
    """The later restore has placed nothing yet, and that says nothing about the earlier one."""
    apply(planned["id"])
    later = ask(backup=backed["id"], volumes={"pgdata": "pgdata"})
    sim.fail_import = "Create custom volume from backup: no room"
    apply(later["id"])
    sim.fail_import = None
    newer, older = restores(api)["restores"]
    assert (newer["id"], newer["status"]) == (later["id"], "failed")
    assert (older["id"], older["status"]) == (planned["id"], "completed")
    assert older["discardable"] is True
    done = apply(clear(api, planned["id"])["id"])
    assert operation(api, done["id"])["status"] == "completed"
    assert volume(sim, planned["volumes"][0]["kept"]) is None


def test_a_failed_import_leaves_the_stack_as_the_restores_cut_swap_left_it(api, planned, apply,
                                                                          ask, sim):
    sim.hold.add("Stopping instance")
    apply(planned["id"])                    # the swap ends unknown at the stop
    sim.hold.clear()
    assert stack_of(api)["status"] == "unknown"
    apply(clear(api, planned["id"])["id"])  # what it imported is discarded
    again = ask(**{"continue": planned["id"]})
    sim.fail_import = "Create custom volume from backup: no room"
    first = operation(api, apply(again["id"])["id"])
    assert first["kind"] == "restore-import" and first["status"] == "failed"
    # Not `active`, as it was before the restore: the stop is still unsettled.
    assert stack_of(api)["status"] == "unknown"


def test_a_failed_import_leaves_the_stack_as_it_was_when_that_plan_was_applied(
        api, planned, apply, ask, sim, stacks_app):
    sim.fail_import = "Create custom volume from backup: no room"
    apply(planned["id"])
    assert stack_of(api)["status"] == "active"
    with stacks_app.app_context():
        stacks.get_stack("shop").status = "failed"      # as an apply that failed since leaves it
        db.session.commit()
    first = operation(api, apply(ask(**{"continue": planned["id"]})["id"])["id"])
    assert first["status"] == "failed"
    assert stack_of(api)["status"] == "failed"          # the failed apply is not hidden


def test_a_restore_is_not_continued_once_the_stacks_volumes_changed(api, backed, put, ask, apply,
                                                                   sim):
    put(COPY, name="copy")
    planned = ask("copy", backup=backed["id"], volumes=MAP)
    sim.fail_import = "Create custom volume from backup: no room"
    apply(planned["id"])
    sim.fail_import = None
    assert put(COPY.replace("pgdata", "rows"), name="copy").status_code == 201
    refused = ask("copy", 422, **{"continue": planned["id"]})
    assert refused["title"] == "Invalid volume map"
    assert "changed since this restore began" in refused["detail"]
    assert refused["problems"] == ["pgdata: the stack declares no volume pgdata"]


def test_a_restore_whose_backups_record_is_gone_is_continued_only_without_it(
        api, planned, apply, ask, sim):
    """Deleting a target removes corral's record of its backups."""
    sim.hold.add("Stopping instance")
    apply(planned["id"])
    sim.hold.clear()
    assert api.delete("/api/v1/backups/targets/nas", headers=ADMIN).status_code == 204
    # Imported already, the swap is finished from what Incus holds.
    carry_on(api, ask, apply, planned, sim)


def test_a_restore_that_still_has_to_read_a_backup_whose_record_is_gone_is_refused(
        api, planned, apply, ask, sim):
    sim.fail_import = "Create custom volume from backup: no room"
    apply(planned["id"])
    sim.fail_import = None
    assert api.delete("/api/v1/backups/targets/nas", headers=ADMIN).status_code == 204
    refused = ask(expect=409, **{"continue": planned["id"]})
    assert refused["title"] == "Not a complete backup"
    assert "is gone" in refused["detail"] and "pgdata" in refused["detail"]


def test_a_restore_is_continued_only_by_its_stack_and_while_it_is_unfinished(
        api, planned, apply, ask, put, sim):
    put(COPY, name="copy")
    sim.fail_import = "no room"
    apply(planned["id"])
    sim.fail_import = None
    refused = ask("copy", 409, **{"continue": planned["id"]})
    assert refused["title"] == "Nothing to continue" and "another stack" in refused["detail"]
    carry_on(api, ask, apply, planned, sim, imports=True)
    refused = ask(expect=409, **{"continue": planned["id"]})
    assert refused["title"] == "Nothing to continue" and "completed" in refused["detail"]


def test_a_cut_swap_is_finished_without_the_backup(api, restic, planned, apply, ask, sim,
                                                   server):
    """The services are down: what is left needs Incus only."""
    sim.lose_answer["rename"] = 1
    apply(planned["id"])
    server.stop()
    carry_on(api, ask, apply, planned, sim)


# -- the steps' own refusals ----------------------------------------------------------------------

def test_nothing_is_moved_aside_unless_its_replacement_is_there(api, planned, apply, held, sim,
                                                               stacks_app):
    first = apply(planned["id"])
    run(stacks_app, first["id"])
    del sim.volumes[("default", "corral", planned["volumes"][0]["incoming"])]
    assert run(stacks_app, held[-1]) == "failed"
    second = operation(api, held[-1])
    assert steps(second)[:3] == [("stop-instance", "succeeded"), ("keep-volume", "failed"),
                                 ("place-volume", "skipped")]
    assert "no step of this restore" in second["error"]
    assert volume(sim, "shop-pgdata")["data"] == OLD and of_restore(sim) == {}


def test_a_volume_is_made_the_stacks_only_once_the_rest_of_its_swap_is_done(
        api, planned, apply, held, sim, stacks_app):
    first = apply(planned["id"])
    run(stacks_app, first["id"])
    with stacks_app.app_context():
        db.session.execute(db.delete(OperationStep).filter(
            OperationStep.operation_id == held[-1],
            OperationStep.action.in_(["keep-volume", "place-volume"])))
        db.session.commit()
    assert run(stacks_app, held[-1]) == "failed"
    marking = next(s for s in operation(api, held[-1])["steps"] if s["action"] == "mark-placed")
    assert marking["status"] == "failed" and "is not in place yet" in marking["detail"]
    assert volume(sim, "shop-pgdata")["data"] == OLD
    with stacks_app.app_context():
        assert not db.session.get(Restore, planned["id"]).volumes[0].get("placed")


def test_a_volume_is_not_made_the_stacks_while_the_one_it_replaces_still_is(
        api, planned, apply, held, sim, stacks_app):
    """Both renames were made and the kept volume is not marked yet. The client's guard lets
    the write through, since the volume is the restore's incoming one: only this step's own
    check stops two volumes from being the stack's pgdata."""
    first = apply(planned["id"])
    run(stacks_app, first["id"])
    (entry,) = planned["volumes"]
    for old, new in ((entry["name"], entry["kept"]), (entry["incoming"], entry["name"])):
        sim.volumes[("default", "corral", new)] = sim.volumes.pop(("default", "corral", old))
    with stacks_app.app_context():
        db.session.execute(db.delete(OperationStep).filter(
            OperationStep.operation_id == held[-1],
            OperationStep.action.in_(["keep-volume", "place-volume"])))
        db.session.commit()
    assert run(stacks_app, held[-1]) == "failed"
    marking = next(s for s in operation(api, held[-1])["steps"] if s["action"] == "mark-placed")
    assert marking["status"] == "failed"
    assert "is not in place yet: mark-kept, mark-placed still to do" in marking["detail"]
    assert volume(sim, entry["name"])["config"][RESTORE_KEY] == planned["id"]
    assert volume(sim, entry["kept"])["config"][VOLUME_KEY] == "pgdata"
    with stacks_app.app_context():
        assert not db.session.get(Restore, planned["id"]).volumes[0].get("placed")


@pytest.mark.parametrize("kind", ["kept", "left"])
def test_a_clear_step_deletes_only_what_still_carries_its_restores_key(
        api, planned, apply, held, sim, stacks_app, kind):
    """The volume became the stack's own between the plan's apply and the step."""
    first = apply(planned["id"])
    assert run(stacks_app, first["id"]) == "completed"
    if kind == "left":
        sim.hold.add("Stopping instance")
    assert run(stacks_app, held[-1]) == ("unknown" if kind == "left" else "completed")
    sim.hold.clear()
    name = planned["volumes"][0]["incoming" if kind == "left" else "kept"]
    done = apply(clear(api, planned["id"])["id"])
    config = volume(sim, name)["config"]
    for key in (RESTORE_KEY, REPLACED_KEY, ROLE_KEY):
        config.pop(key, None)
    config[VOLUME_KEY] = "other"
    assert run(stacks_app, done["id"]) == "failed"
    (step,) = operation(api, done["id"])["steps"]
    assert "refused by the ownership guard" in step["detail"]
    assert ("was not imported by restore" if kind == "left" else "was not kept by restore") \
        in step["detail"]
    assert volume(sim, name) is not None


def _run_step(app, action, params, **extras):
    """One step of a restore's swap, run by the dispatcher against what the stack holds."""
    with app.app_context():
        stack = stacks.get_stack("shop")
        made = Operation(stack_id=stack.id, kind="restore", created_by="test")
        db.session.add(made)
        db.session.flush()
        runner.add_steps(made, [{"action": action, "target": params["name"], "summary": action,
                                 "params": params,
                                 "timeout": restore_actions.ACTIONS[action].timeout}])
        db.session.commit()
        with incus_for(registered_cluster()) as incus:
            dispatcher.run(made.id, actions=restore_actions.ACTIONS, incus=incus,
                           extras={"stack": stack.id, "revision": 1, "restore": "r", **extras},
                           settle=lambda done: None)
        step = db.session.execute(db.select(OperationStep).filter_by(
            operation_id=made.id)).scalar_one()
        return step.status, step.detail


def _device(sim, source):
    params = {"project": "default", "member": "node01", "name": "shop-db", "service": "db",
              "slot": None, "devices": {"vol-pgdata": source}}
    sim.volumes[("default", "corral", "elsewhere")] = {"config": {}}
    return params


def test_a_disk_device_is_never_changed_on_a_running_instance(api, shop, sim, stacks_app):
    """A change Incus refuses there unmounts the volume, and nothing shows it (lab)."""
    status, detail = _run_step(stacks_app, "point-devices", _device(sim, "elsewhere"))
    assert status == "failed" and "only while its instance is stopped" in detail
    assert sim.instance("shop-db")["devices"]["vol-pgdata"]["source"] == "shop-pgdata"
    assert not [r for r in sim.requests if r.method == "PUT"
                and r.url.path.endswith("/instances/shop-db")]


def test_a_device_is_pointed_only_at_a_volume_that_exists(api, shop, sim, stacks_app):
    sim.instance("shop-db")["status"] = "Stopped"
    status, detail = _run_step(stacks_app, "point-devices", _device(sim, "nowhere"))
    assert status == "failed" and "volume nowhere" in detail and "does not exist" in detail
    assert sim.instance("shop-db")["devices"]["vol-pgdata"]["source"] == "shop-pgdata"
    status, detail = _run_step(stacks_app, "point-devices", _device(sim, "elsewhere"))
    assert status == "succeeded", detail
    assert sim.instance("shop-db")["devices"]["vol-pgdata"]["source"] == "elsewhere"
    status, detail = _run_step(stacks_app, "point-devices", _device(sim, "elsewhere"))
    assert status == "succeeded" and "already name" in detail


@pytest.mark.parametrize("vanishes, status, why", [
    (False, "failed", "read back, the devices still differ"),
    (True, "unknown", "its Incus operation vanished and the devices still differ")],
    ids=["Incus said done", "its operation vanished"])
def test_a_device_change_that_was_not_made_is_not_taken_for_done(api, shop, sim, stacks_app,
                                                                vanishes, status, why):
    """Otherwise the service would start on the volume that was replaced."""
    sim.instance("shop-db")["status"] = "Stopped"
    sim.ignore_update.add("shop-db")
    if vanishes:
        sim.vanish.add("Updating instance")
    found, detail = _run_step(stacks_app, "point-devices", _device(sim, "elsewhere"))
    assert found == status and why in detail
    assert sim.instance("shop-db")["devices"]["vol-pgdata"]["source"] == "shop-pgdata"
    # Made after all, a change whose operation vanished is confirmed by the devices.
    sim.ignore_update.clear()
    found, detail = _run_step(stacks_app, "point-devices", _device(sim, "elsewhere"))
    assert found == "succeeded", detail
    assert sim.instance("shop-db")["devices"]["vol-pgdata"]["source"] == "elsewhere"


def test_a_device_the_instance_no_longer_has_is_not_made(api, shop, sim, stacks_app):
    sim.instance("shop-db")["status"] = "Stopped"
    params = {**_device(sim, "elsewhere"), "devices": {"vol-logs": "elsewhere"}}
    status, detail = _run_step(stacks_app, "point-devices", params)
    assert status == "failed" and "has no device vol-logs any more" in detail
    assert "vol-logs" not in sim.instance("shop-db")["devices"]


def test_a_secret_the_backup_does_not_hold_is_not_set(api, shop, stacks_app):
    class Described:
        secrets = {"another": "value"}
    before = password(stacks_app)
    status, detail = _run_step(stacks_app, "set-secrets",
                               {"name": "shop", "names": ["db-password"]}, described=Described)
    assert status == "failed" and "the backup holds no secret db-password" in detail
    assert password(stacks_app) == before


class _Engine:
    """An engine that gives every byte, and may then say that what it read did not match."""

    def __init__(self, data: bytes, ends_well: bool):
        self._data, self._ends_well = data, ends_well

    @contextmanager
    def read(self, stored, name, timeout):
        yield io.BytesIO(self._data)
        if not self._ends_well:
            raise EngineError(f"restic could not read {name}: a pack did not match its hash")


def test_the_archives_end_is_sent_only_once_the_engine_ended_well(sim):
    """Incus takes the end of the request for the end of the archive (lab, 2026-12-23)."""
    sim.volumes[("default", "corral", "source")] = {"config": {}, "data": DATA}
    whole = sim._export_volume(httpx.Request("POST", "https://x/1.0/y"), "corral",
                               "source").content
    stored = archive.copy(iter([whole]))
    arrival = importing.Arrival("pgdata", "in-0", "corral", "2GiB", "s", stored.bytes,
                                stored.sha256, None)
    good = b"".join(importing.archive(_Engine(whole, True), arrival, 60)({"k": "v"}))
    assert archive.copy(iter([good])).bytes > len(DATA)
    sent = []
    with pytest.raises(EngineError, match="did not match its hash"):
        for piece in importing.archive(_Engine(whole, False), arrival, 60)({"k": "v"}):
            sent.append(piece)
    assert b"".join(sent) == good[:-1024]
    with pytest.raises(archive.BrokenArchive):
        archive.copy(iter(sent))


# -- what a restore kept, or left -----------------------------------------------------------------

def clear(api, restore_id, expect=201, name="shop"):
    response = api.post(f"/api/v1/stacks/{name}/restores/{restore_id}/delete-plans",
                        headers=OPERATOR)
    assert response.status_code == expect, response.get_json()
    return response.get_json()


def test_what_a_restore_kept_is_deleted_through_a_plan(api, planned, apply, sim, plan):
    apply(planned["id"])
    kept = planned["volumes"][0]["kept"]
    clearing = clear(api, planned["id"])
    assert clearing["kind"] == "restore-clear" and clearing["restore"] == planned["id"]
    assert clearing["revision"] is None and clearing["books"] == {} and clearing["notes"] == []
    assert clearing["volumes"] == [{"name": kept, "role": "pgdata", "pool": "corral",
                                    "size": "2GiB", "kind": "kept"}]
    (action,) = clearing["actions"]
    assert action["action"] == "delete-restore-volume" and action["target"] == kept
    assert "its data is lost" in action["summary"]
    assert volume(sim, kept) is not None                    # a plan deletes nothing

    done = apply(clearing["id"])
    assert done["kind"] == "restore-clear" and done["restore"] == planned["id"]
    assert operation(api, done["id"])["status"] == "completed"
    assert of_restore(sim) == {} and volume(sim, "shop-pgdata")["data"] == DATA
    stack = stack_of(api)
    assert stack["status"] == "active"
    (listed,) = restores(api)["restores"]
    assert listed["status"] == "completed" and listed["discardable"] is False
    assert listed["volumes"][0]["kept"] is None
    assert clear(api, planned["id"], 409)["title"] == "Nothing to delete"
    assert clear(api, planned["id"], 404, name="nowhere")["title"] == "No such stack"
    assert plan()["actions"] == []


def test_a_clear_plan_is_stale_once_the_volumes_changed(api, planned, apply, sim):
    apply(planned["id"])
    clearing = clear(api, planned["id"])
    sim.instance("shop-db")["status"] = "Stopped"
    assert apply(clearing["id"], 409)["title"] == "Plan is stale"
    assert volume(sim, planned["volumes"][0]["kept"]) is not None


def test_what_an_unfinished_restore_imported_is_discarded_before_its_swap(api, backed, planned,
                                                                         apply, ask, sim):
    sim.hold.add("Stopping instance")
    apply(planned["id"])
    sim.hold.clear()
    incoming = planned["volumes"][0]["incoming"]
    clearing = clear(api, planned["id"])
    assert clearing["volumes"] == [{"name": incoming, "role": "pgdata", "pool": "corral",
                                    "size": "2GiB", "kind": "left"}]
    assert operation(api, apply(clearing["id"])["id"])["status"] == "completed"
    assert of_restore(sim) == {} and volume(sim, "shop-pgdata")["data"] == OLD
    # The stack is as the cut left it, and free for another restore, or for this one again.
    assert stack_of(api)["status"] == "unknown"
    options = api.get(f"/api/v1/backups/{backed['id']}/restore-options", headers=VIEWER)
    assert options.get_json()["targets"][0]["unfinished_restore"] is None
    ask(backup=backed["id"], volumes={"pgdata": "pgdata"})
    carry_on(api, ask, apply, planned, sim, imports=True)


def test_what_a_failed_import_left_in_a_new_stack_is_discarded(api, target, put, plan, apply,
                                                               take, ask, sim):
    """The first volume was imported and never renamed, so no swap began: the stack has no
    volume of its own that could be under another name."""
    assert put(TWO).status_code in (200, 201)
    apply(plan()["id"])
    for held_ in sim.volumes.values():
        held_["data"] = DATA
    target()
    take()
    (backup,) = api.get("/api/v1/backups", headers=VIEWER).get_json()["backups"]
    put(TWO.replace("name: shop", "name: copy"), name="copy")
    planned = ask("copy", backup=backup["id"], volumes={"pgdata": "pgdata", "logs": "logs"})
    one, other = planned["volumes"]
    assert (one["mode"], other["mode"]) == ("create", "create")
    sim.fail_import = {other["incoming"]: "Create custom volume from backup: no room"}
    first = operation(api, apply(planned["id"])["id"])
    assert steps(first) == [("import-volume", "succeeded"), ("import-volume", "failed")]
    sim.fail_import = None
    (listed,) = restores(api, "copy")["restores"]
    assert listed["status"] == "failed" and listed["discardable"] is True
    clearing = clear(api, planned["id"], name="copy")
    assert clearing["volumes"] == [{"name": one["incoming"], "role": one["to"],
                                    "pool": "corral", "size": one["size"], "kind": "left"}]
    assert operation(api, apply(clearing["id"])["id"])["status"] == "completed"
    assert of_restore(sim) == {}


def test_volumes_with_a_restores_keys_and_no_record_are_shown_and_can_be_deleted(
        api, shop, sim, apply):
    stack = shop["config"][STACK_KEY]
    sim.volumes[("default", "corral", "corral-replaced-zzzzzzzz-0")] = {
        "config": {STACK_KEY: stack, REPLACED_KEY: "zzzzzzzz", ROLE_KEY: "pgdata",
                   "size": "2GiB"}}
    listed = restores(api)
    assert listed["restores"] == [] and listed["unrecorded"] == [{
        "name": "corral-replaced-zzzzzzzz-0", "pool": "corral", "member": "node01",
        "size": "2GiB", "used": 64 * 2**20, "restore": "zzzzzzzz", "role": "pgdata",
        "kind": "kept"}]
    done = apply(clear(api, "zzzzzzzz")["id"])
    assert done["restore"] is None and operation(api, done["id"])["status"] == "completed"
    assert list(sim.volumes.values()) == [shop]


def test_a_clear_deletes_no_volume_an_instance_mounts(api, planned, apply, sim):
    apply(planned["id"])
    kept = planned["volumes"][0]["kept"]
    sim.instance("shop-web")["devices"]["old"] = {"type": "disk", "pool": "corral",
                                                  "source": kept, "path": "/old"}
    refused = clear(api, planned["id"], 409)
    assert refused["title"] == "Plan refused"
    assert refused["problems"] == [f"instance shop-web still mounts {kept} (device old)"]


def test_when_incus_cannot_be_read_no_volume_is_shown_as_absent(api, planned, apply,
                                                                monkeypatch):
    apply(planned["id"])

    def unreachable(incus, stack_id):
        raise IncusUnreachable("no member answered")
    monkeypatch.setattr(restore_plan, "look", unreachable)
    listed = restores(api)
    assert listed["incus"] == "unknown" and listed["reason"] == "no member answered"
    (shown,) = listed["restores"]
    assert shown["status"] == "completed" and shown["discardable"] is False
    assert shown["volumes"] == [{"role": "pgdata", "from": "pgdata", "kept": None,
                                 "incoming": None}]
    assert api.get("/api/v1/stacks/nowhere/restores", headers=VIEWER).status_code == 404


def test_a_volume_whose_use_cannot_be_read_shows_it_as_unknown(api, planned, apply, sim):
    apply(planned["id"])
    sim.members[0]["url"] = ""
    (shown,) = restores(api)["restores"]
    assert shown["volumes"][0]["kept"]["used"] is None
    assert shown["volumes"][0]["kept"]["size"] == "2GiB"


# -- who, and what is never written ---------------------------------------------------------------

def test_who_may_restore(api, backed, planned):
    body = {"backup": backed["id"], "volumes": {"pgdata": "pgdata"}}
    assert api.post("/api/v1/stacks/shop/restore-plans", json=body,
                    headers=VIEWER).status_code == 403
    assert api.post(f"/api/v1/plans/{planned['id']}/apply", headers=VIEWER).status_code == 403
    assert api.post(f"/api/v1/stacks/shop/restores/{planned['id']}/delete-plans",
                    headers=VIEWER).status_code == 403
    for url in (f"/api/v1/backups/{backed['id']}/restore-options", "/api/v1/stacks/shop/restores",
                f"/api/v1/plans/{planned['id']}"):
        assert api.get(url, headers=VIEWER).status_code == 200
        assert api.get(url).status_code == 401


def test_no_secret_reaches_a_plan_a_step_or_an_error(api, restic, backed, put, ask, apply, sim,
                                                     server, stacks_app):
    """Not the stacks' secrets, the backup's, the recovery key or the target's password."""
    put(COPY, name="copy")
    theirs, ours = password(stacks_app), password(stacks_app, "copy")
    planned = ask("copy", backup=backed["id"], volumes={"pgdata": "pgdata"})
    sim.fail_import = f"tar: {theirs} {ours} {server.settings()['password']}"
    apply(planned["id"])
    sim.fail_import = None
    apply(ask("copy", **{"continue": planned["id"]})["id"])
    assert password(stacks_app, "copy") == theirs
    with stacks_app.app_context():
        key = decrypt(db.session.execute(db.select(RecoveryKey)).scalar_one().key_encrypted)
        written = json.dumps([
            [p.document for p in db.session.execute(db.select(Plan)).scalars()],
            [[s.params, s.detail, s.summary, s.target]
             for s in db.session.execute(db.select(OperationStep)).scalars()],
            [o.error for o in db.session.execute(db.select(Operation)).scalars()],
            [[r.volumes, r.secrets, r.error]
             for r in db.session.execute(db.select(Restore)).scalars()],
            [s.status for s in db.session.execute(db.select(Stack)).scalars()],
        ])
    assert "tar: *** *** ***" in written
    for secret in (theirs, ours, key, server.settings()["password"]):
        assert secret not in written
    listed = json.dumps([restores(api, "copy"), api.get("/api/v1/activity",
                                                        headers=VIEWER).get_json()])
    for secret in (theirs, ours, key, server.settings()["password"]):
        assert secret not in listed
