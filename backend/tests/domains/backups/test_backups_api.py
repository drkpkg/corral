"""Backups end to end: a simulated Incus, a real FTP server and the real restic (ADR 0020)."""

import json
import os

import pytest

from domains.backups import description, service
from domains.backups.models import Backup, RecoveryKey, Target
from domains.operations import runner
from domains.operations.models import Operation
from domains.stacks.models import Stack
from infrastructure.database import db
from infrastructure.incus.ownership import BACKUP_KEY
from shared.encryption import decrypt
from tests.domains.backups.conftest import DATA, MARKED, URL, GiB
from tests.domains.stacks.conftest import ADMIN, OPERATOR, VIEWER

pytestmark = pytest.mark.postgres


def only(api):
    (backup,) = api.get(URL, headers=VIEWER).get_json()["backups"]
    return backup


def files(server):
    return [p for p in server.root.rglob("*") if p.is_file()]


@pytest.mark.parametrize("encrypted", [True, False])
def test_a_backup_is_stored_read_back_and_leaves_nothing_in_incus(
        api, target, shop, take, sim, server, stacks_app, encrypted):
    target(encrypted=encrypted)
    take()
    backup = only(api)
    assert backup["status"] == "stored" and backup["error"] is None
    assert backup["bytes_read"] > len(DATA) and backup["bytes_added"] > len(DATA) * 0.9
    assert list(sim.volumes.values()) == [shop] and not shop["snapshots"]

    checked = api.post(f"/api/v1/backups/{backup['id']}/check", headers=OPERATOR)
    assert checked.status_code == 202
    backup = only(api)
    assert backup["status"] == "readable" and backup["readable_at"] and not backup["check_error"]
    assert backup["checking"] is False
    assert api.get("/api/v1/backups", headers=VIEWER).get_json()["backups"] == [backup]
    # The stack itself did not change.
    stack = api.get("/api/v1/stacks/shop", headers=VIEWER).get_json()
    assert stack["status"] == "active" and stack["last_operation"]["kind"] == "apply"

    with stacks_app.app_context():
        row = db.session.get(Backup, backup["id"])
        key = decrypt(db.session.execute(db.select(RecoveryKey)).scalar_one().key_encrypted)
        engine = service.repository(db.session.execute(db.select(Target)).scalar_one(),
                                     db.session.get(Stack, row.stack_id), key)
        with engine, engine.read(row.description, description.DESCRIPTION, 60) as stream:
            text = stream.read()
        described = json.loads(text)
        password = service.stacks.secret_values(row.stack_id)["db-password"]
    assert described["manifest"] == MARKED and described["stack"]["name"] == "shop"
    assert password.encode() not in text
    assert json.loads(description.secrets_box(key).decrypt(described["secrets"])) == {
        "db-password": password}


def test_a_second_backup_sends_only_what_changed(api, target, shop, take):
    """The archive's index names the copy it was exported from, so its first piece is new every
    time (at most 8 MiB, restic's largest). The rest of an unchanged volume is not sent again."""
    shop["data"] = os.urandom(32 << 20)
    target()
    take()
    take()
    newest, first = api.get(URL, headers=VIEWER).get_json()["backups"]
    assert first["bytes_added"] > 32 << 20
    assert newest["bytes_added"] < first["bytes_added"] / 3


def test_an_archive_cut_by_incus_is_not_a_backup(api, target, shop, take, sim, server):
    target()
    sim.cut_export = True
    take()
    backup = only(api)
    assert backup["status"] == "failed" and "archive" in backup["error"]
    assert not [p for p in files(server) if p.parent.name == "snapshots"]
    assert list(sim.volumes.values()) == [shop] and not shop["snapshots"]
    refused = api.post(f"/api/v1/backups/{backup['id']}/check", headers=OPERATOR)
    assert refused.status_code == 409


def test_a_backup_damaged_on_the_target_is_not_readable(api, target, shop, take, server):
    target()
    take()
    url = f"/api/v1/backups/{only(api)['id']}/check"
    api.post(url, headers=OPERATOR)
    assert only(api)["status"] == "readable"
    pack = max((p for p in files(server) if p.parent.parent.name == "data"),
               key=lambda p: p.stat().st_size)
    data = bytearray(pack.read_bytes())
    data[1000] ^= 1
    pack.write_bytes(data)
    api.post(url, headers=OPERATOR)
    backup = only(api)
    assert backup["status"] == "stored" and backup["check_error"]


@pytest.mark.parametrize("how", ["down", "cut"])
def test_a_check_that_could_not_read_says_nothing_of_the_backup(api, target, shop, take, memory,
                                                                stacks_app, how):
    """The target does not answer, or stops in the middle of a volume. The level is what says
    which backup retention never lets go."""
    target()
    take()
    url = f"/api/v1/backups/{only(api)['id']}/check"
    api.post(url, headers=OPERATOR)
    setattr(memory, how, True)
    operation = api.post(url, headers=OPERATOR).get_json()["operation"]
    backup = only(api)
    assert backup["status"] == "readable" and "did not answer" in backup["check_error"]
    assert api.get(f"/api/v1/operations/{operation}", headers=VIEWER).get_json()[
        "status"] == "unknown"
    setattr(memory, how, False)
    api.post(url, headers=OPERATOR)
    assert only(api)["check_error"] is None


def test_a_check_that_reads_something_else_lowers_the_backup(api, target, shop, take, memory):
    """The engine was content with what it read, and corral's own hash was not."""
    target()
    take()
    url = f"/api/v1/backups/{only(api)['id']}/check"
    api.post(url, headers=OPERATOR)
    for spoil in (lambda content: content[:len(content) // 2],
                  lambda content: content.replace(DATA[:50], bytes(50))):
        memory.spoil = None
        api.post(url, headers=OPERATOR)
        assert only(api)["status"] == "readable"
        memory.spoil = spoil
        api.post(url, headers=OPERATOR)
        assert only(api)["status"] == "stored" and only(api)["check_error"]


def test_a_check_in_progress_shows_and_is_not_started_twice(api, target, shop, take, stacks_app,
                                                             monkeypatch):
    target()
    take()
    url = f"/api/v1/backups/{only(api)['id']}/check"
    with monkeypatch.context() as patched:
        patched.setattr(runner, "queue", lambda operation: None)
        assert api.post(url, headers=OPERATOR).get_json()["checking"] is True
        assert only(api)["checking"] is True and only(api)["status"] == "stored"
        assert api.post(url, headers=OPERATOR).status_code == 409
    with stacks_app.app_context():
        runner.resume_abandoned(("long",))
    assert only(api)["checking"] is False and only(api)["status"] == "readable"


def test_it_is_refused_until_the_recovery_key_was_downloaded(target, shop, take):
    target(key=False)
    assert take(409)["title"] == "Recovery key not downloaded"


def test_it_is_refused_when_nothing_is_marked(api, target, put, plan, apply, take):
    target()
    put()
    apply(plan()["id"])
    assert take(409)["title"] == "Nothing to back up"
    assert api.get(URL, headers=VIEWER).get_json() == {
        "backups": [], "volumes": [], "copy": None, "schedule": None, "runs": []}


@pytest.mark.parametrize("driver, used, title", [
    ("btrfs", 199.5, "Not enough space"), ("dir", 197, "Not enough space"),
    ("dir", None, "Free space unknown"), ("btrfs", None, "Free space unknown")])
def test_it_is_refused_without_room_for_the_copies(api, target, shop, take, sim, driver, used,
                                                   title):
    target()
    sim.pools["corral"]["driver"] = driver
    sim.pools["corral"]["space"]["used"] = None if used is None else int(used * GiB)
    assert take(409)["title"] == title
    assert only_volumes(sim) == [shop] and "snapshots" not in shop


def only_volumes(sim):
    return list(sim.volumes.values())


def test_a_dir_pool_with_room_is_accepted(api, target, shop, take, sim):
    target()
    sim.pools["corral"]["driver"] = "dir"
    sim.pools["corral"]["space"]["used"] = 195 * GiB
    take()
    assert only(api)["status"] == "stored"


def test_an_open_backup_blocks_only_what_it_has_to(api, target, shop, take, sim, plan, apply,
                                                   put, stacks_app, monkeypatch):
    """`backup` holds the stack; `backup-store` lets an apply go on, and a delete wait."""
    target()
    apply_plan, delete_plan = plan()["id"], plan(kind="delete")["id"]
    queued = []
    monkeypatch.setattr(runner, "queue", lambda operation: queued.append(operation.id))
    take()
    assert apply(apply_plan, 409)["title"] == "An operation is open"
    assert take(409)["title"] == "An operation is open"
    busy = api.delete("/api/v1/backups/targets/nas", headers=ADMIN)
    assert busy.status_code == 409

    with stacks_app.app_context():
        service.run_operation(queued[0])
    copies = [v for v in only_volumes(sim) if BACKUP_KEY in v["config"]]
    assert len(copies) == 1 and copies[0]["data"] == DATA
    assert "user.corral.volume" not in copies[0]["config"]
    # The copy is there now, and a plan sees neither work to do nor a conflict in it.
    again = plan()
    assert [a for a in again["actions"] if a["action"].endswith("volume")] == []
    assert apply(delete_plan, 409)["title"] == "An operation is open"
    apply(apply_plan)

    monkeypatch.undo()
    with stacks_app.app_context():
        assert queued[1] in runner.resume_abandoned(("long",))
    assert only(api)["status"] == "stored"
    assert only_volumes(sim) == [shop]


def test_each_worker_resumes_only_its_own_queue(target, shop, take, stacks_app, monkeypatch):
    target()
    monkeypatch.setattr(runner, "queue", lambda operation: None)
    take()
    with stacks_app.app_context():
        assert runner.resume_abandoned(("operations",)) == []
        assert len(runner.resume_abandoned(("long",))) == 1


def test_a_copy_nobody_vouches_for_is_made_again(api, target, shop, take, sim, stacks_app,
                                                 monkeypatch):
    """The worker died after asking for the copy and before noting its operation."""
    target()
    with monkeypatch.context() as patched:
        patched.setattr(runner, "queue", lambda operation: None)
        backup = take()
    (key,) = sim.volumes
    with stacks_app.app_context():
        row = db.session.get(Backup, backup["id"])
        sim.volumes[(key[0], key[1], row.volumes[0]["copy"])] = {
            "config": {"user.corral.stack": row.stack_id, BACKUP_KEY: row.id}, "data": b"half"}
        runner.resume_abandoned(("long",))
    backup = only(api)
    assert backup["status"] == "stored" and backup["bytes_read"] > len(DATA)


def test_an_unknown_end_deletes_nothing_until_the_next_backup(api, target, shop, take, sim):
    target()
    sim.vanish.add("Copying storage volume")
    take()
    assert only(api)["status"] == "unknown"
    assert len(sim.volumes) == 2 and len(shop["snapshots"]) == 1
    sim.vanish.clear()
    take()
    statuses = [b["status"] for b in api.get(URL, headers=VIEWER).get_json()["backups"]]
    assert statuses == ["stored", "unknown"]
    assert only_volumes(sim) == [shop] and not shop["snapshots"]


@pytest.mark.parametrize("others, status", [(192, "stored"), (195, "failed")])
def test_what_an_earlier_backup_left_does_not_block_the_next_one(api, target, shop, take, sim,
                                                                 memory, monkeypatch, others,
                                                                 status):
    """On a pool that shares no blocks, a snapshot and a copy that were left can take the room
    that the next backup needs. Its first step removes them, and then the room is known."""
    sim.pools["corral"]["driver"] = "dir"
    taken, resources = {"GiB": 192}, type(sim)._pool_resources

    def measured(self, request, name):
        whole = sum(1 + len(v.get("snapshots", {})) for v in self.volumes.values())
        self.pools[name]["space"]["used"] = (taken["GiB"] + 2 * whole) * GiB
        return resources(self, request, name)
    monkeypatch.setattr(type(sim), "_pool_resources", measured)
    target()
    sim.vanish.add("Copying storage volume")
    take()
    assert only(api)["status"] == "unknown" and len(sim.volumes) == 2 and shop["snapshots"]
    sim.vanish.clear()
    taken["GiB"] = others
    take()
    newest = api.get(URL, headers=VIEWER).get_json()["backups"][0]
    assert newest["status"] == status
    assert only_volumes(sim) == [shop] and not shop["snapshots"]
    if status == "failed":
        assert "3072 MiB free" in newest["error"]
        assert take(409)["title"] == "Not enough space"     # nothing is left to remove


def test_deleting_a_target_forgets_its_backups_and_keeps_the_files(api, target, shop, take,
                                                                   server, stacks_app):
    target()
    take()
    before = len(files(server))
    assert api.delete("/api/v1/backups/targets/nas", headers=ADMIN).status_code == 204
    assert api.get("/api/v1/backups", headers=VIEWER).get_json()["backups"] == []
    assert len(files(server)) == before
    with stacks_app.app_context():
        kinds = db.session.execute(db.select(Operation.kind)).scalars().all()
    assert "backup-store" in kinds                      # what was done stays in the activity
    assert api.get("/api/v1/activity", headers=VIEWER).status_code == 200


def test_who_may_take_and_check(api, target, shop):
    target()
    assert api.post(URL, json={"target": "nas"}, headers=VIEWER).status_code == 403
    assert api.post("/api/v1/backups/x/check", headers=VIEWER).status_code == 403
    assert api.post("/api/v1/backups/x/check", headers=OPERATOR).status_code == 404
    assert api.post(URL, json={"target": "none"}, headers=OPERATOR).status_code == 404
    assert api.post(URL, json={}, headers=OPERATOR).status_code == 422
