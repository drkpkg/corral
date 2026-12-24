"""
Direct actions on instances (ADR 0015), managed or not, against a simulated Incus: roles, the
two guards, typed confirmations, what a stack's instance refuses, and the record of every write.
"""

import json
import time

import pytest
from flask import g

from shared.auth import Principal
from tests.domains.stacks.conftest import ADMIN, OPERATOR, VIEWER

pytestmark = pytest.mark.postgres
KEY = "user.corral.stack"
BASE = "/api/v1/instances/default"


@pytest.fixture
def hand(sim):
    """An instance made by hand: no corral keys."""
    sim.add_unmanaged("dns")
    sim.instance("dns")["config"] = {"limits.memory": "256MiB", "environment.TOKEN": "s3cr3t",
                                     "image.description": "Debian 13",
                                     "volatile.idmap.base": "0"}
    return sim.instance("dns")


@pytest.fixture
def stacked(put, plan, apply, sim):
    put()
    apply(plan()["id"])
    return sim.instance("shop-web")


def history(api, name):
    return api.get(f"{BASE}/{name}/history", headers=VIEWER).get_json()["actions"]


# -- access -----------------------------------------------------------------------------------

@pytest.mark.parametrize("method,path,role", [
    ("post", "/dns/state", OPERATOR), ("post", "/dns/snapshots", OPERATOR),
    ("delete", "/dns/snapshots/s1", OPERATOR), ("patch", "/dns/config", ADMIN),
    ("patch", "/dns/devices", ADMIN),
    ("post", "/dns/delete", ADMIN), ("post", "/dns/snapshots/s1/restore", ADMIN),
])
def test_each_write_needs_its_role(api, hand, method, path, role):
    assert getattr(api, method)(BASE + path, json={}).status_code == 401
    assert getattr(api, method)(BASE + path, json={}, headers=VIEWER).status_code == 403
    if role is ADMIN:
        assert getattr(api, method)(BASE + path, json={}, headers=OPERATOR).status_code == 403


def test_a_viewer_reads_state_console_and_snapshots(api, hand):
    shown = api.get(f"{BASE}/dns", headers=VIEWER).get_json()
    assert shown["managed"] is False and shown["stack"] is None
    assert shown["config"] == {"image.description": "Debian 13", "limits.memory": "256MiB"}
    assert shown["environment_keys"] == ["TOKEN"]          # names, never values
    assert "s3cr3t" not in str(shown)
    assert shown["state"]["memory_usage"] == 50 * 2**20
    nic = shown["state"]["network"]["eth0"]
    assert nic["bytes_sent"] == 500 and nic["packets_dropped_inbound"] == 2
    assert nic["host_name"] == "veth1a2b" and nic["mtu"] == 1500
    assert api.get(f"{BASE}/dns/console", headers=VIEWER).get_json()["log"].startswith("booting")
    assert api.get(f"{BASE}/nope", headers=VIEWER).status_code == 404


# -- unmanaged instances: everything, recorded -------------------------------------------------

def test_stop_and_start_an_unmanaged_instance(api, hand):
    stopped = api.post(f"{BASE}/dns/state", json={"action": "stop"}, headers=OPERATOR)
    assert stopped.get_json() == {"action": "stop", "outcome": "succeeded", "message": "stop dns"}
    assert hand["status"] == "Stopped"
    api.post(f"{BASE}/dns/state", json={"action": "start"}, headers=OPERATOR)
    assert hand["status"] == "Running"
    assert [(a["action"], a["outcome"], a["principal"]) for a in history(api, "dns")] == [
        ("start", "succeeded", "ana@HOME.EXAMPLE"), ("stop", "succeeded", "ana@HOME.EXAMPLE")]
    assert api.post(f"{BASE}/dns/state", json={"action": "explode"},
                    headers=OPERATOR).status_code == 422


def test_change_the_config_of_an_unmanaged_instance(api, hand):
    response = api.patch(f"{BASE}/dns/config", headers=ADMIN, json={
        "set": {"limits.memory": "512MiB", "environment.TOKEN": "new-s3cr3t"},
    })
    assert response.status_code == 200, response.get_json()
    assert hand["config"]["limits.memory"] == "512MiB"
    assert "new-s3cr3t" not in str(history(api, "dns"))          # env values are masked
    unset = api.patch(f"{BASE}/dns/config", headers=ADMIN, json={"unset": ["limits.memory"]})
    assert unset.status_code == 200 and "limits.memory" not in hand["config"]
    assert unset.get_json()["outcome"] == "succeeded", unset.get_json()
    assert hand["config"]["volatile.idmap.base"] == "0"      # sent back as it was read


@pytest.mark.parametrize("key", ["user.corral.stack", "volatile.eth0.hwaddr", "image.os"])
def test_corrals_own_keys_are_never_changed_by_hand(api, hand, key):
    response = api.patch(f"{BASE}/dns/config", headers=ADMIN, json={"set": {key: "x"}})
    assert response.status_code == 422


def test_add_replace_and_remove_a_device_of_an_unmanaged_instance(api, hand):
    hand["devices"] = {"root": {"type": "disk", "path": "/", "pool": "corral"}}
    data = {"type": "disk", "source": "/srv/data", "path": "/data"}
    added = api.patch(f"{BASE}/dns/devices", headers=ADMIN, json={"set": {"data": data}})
    assert added.get_json()["outcome"] == "succeeded", added.get_json()
    assert hand["devices"]["data"] == data and "root" in hand["devices"]
    assert hand["config"]["volatile.idmap.base"] == "0"
    assert api.get(f"{BASE}/dns", headers=VIEWER).get_json()["own_devices"] == ["data", "root"]
    web = {"type": "proxy", "listen": "tcp:0.0.0.0:8080", "connect": "tcp:127.0.0.1:80"}
    api.patch(f"{BASE}/dns/devices", headers=ADMIN, json={"set": {"web": web},
                                                          "unset": ["data"]})
    assert set(hand["devices"]) == {"root", "web"}
    assert [(a["action"], a["detail"]) for a in history(api, "dns")][0] == (
        "devices", "web connect=tcp:127.0.0.1:80 listen=tcp:0.0.0.0:8080 type=proxy; -data")


@pytest.mark.parametrize("change", [
    {"unset": ["root"]}, {"set": {"eth0": {"type": "nic", "network": "lan"}}},
    {"set": {"bad/name": {"type": "disk"}}}, {"set": {"gpu": {"vendorid": "10de"}}},
    {"set": {"gpu": {"type": "gpu", "id": 0}}}, {},
])
def test_the_root_disk_the_nic_and_malformed_devices_are_refused(api, hand, change):
    response = api.patch(f"{BASE}/dns/devices", headers=ADMIN, json=change)
    assert response.status_code == 422
    assert hand["devices"] == {}


def test_delete_needs_the_name_typed_back(api, hand, sim):
    assert api.post(f"{BASE}/dns/delete", json={}, headers=ADMIN).status_code == 422
    assert api.post(f"{BASE}/dns/delete", json={"confirm": "dn"}, headers=ADMIN).status_code \
        == 422
    assert sim.instance("dns") is not None
    response = api.post(f"{BASE}/dns/delete", json={"confirm": "dns"}, headers=ADMIN)
    assert response.get_json()["outcome"] == "succeeded"       # stopped first, then deleted
    assert sim.instance("dns") is None
    assert history(api, "dns")[0]["action"] == "delete"


def test_snapshots_taken_restored_and_deleted(api, hand, sim):
    assert api.post(f"{BASE}/dns/snapshots", json={"name": "before upgrade"},
                    headers=OPERATOR).status_code == 422
    assert api.post(f"{BASE}/dns/snapshots", json={"name": "pre-upgrade"},
                    headers=OPERATOR).status_code == 201
    shown = api.get(f"{BASE}/dns", headers=VIEWER).get_json()
    assert [s["name"] for s in shown["snapshots"]] == ["pre-upgrade"]
    assert api.post(f"{BASE}/dns/snapshots/pre-upgrade/restore", json={},
                    headers=ADMIN).status_code == 422
    restored = api.post(f"{BASE}/dns/snapshots/pre-upgrade/restore", json={"confirm": "dns"},
                        headers=ADMIN)
    assert restored.get_json()["outcome"] == "succeeded"
    assert sim.restored == [("dns", "pre-upgrade")]
    assert api.delete(f"{BASE}/dns/snapshots/pre-upgrade", headers=OPERATOR).status_code == 200
    assert sim.snapshots[("default", "dns")] == []


# -- a stack's instance: lifecycle yes, config and delete through the manifest -----------------

def test_a_stacks_instance_restarts_but_its_config_and_life_are_the_manifests(api, stacked,
                                                                             sim):
    shown = api.get(f"{BASE}/shop-web", headers=VIEWER).get_json()
    assert shown["managed"] is True and shown["stack"]["name"] == "shop"
    restart = api.post(f"{BASE}/shop-web/state", json={"action": "restart"}, headers=OPERATOR)
    assert restart.get_json()["outcome"] == "succeeded"
    refused = api.patch(f"{BASE}/shop-web/config", json={"set": {"limits.cpu": "4"}},
                        headers=ADMIN)
    assert refused.status_code == 409 and "change its manifest" in refused.get_json()["detail"]
    data = {"type": "disk", "source": "/srv/data", "path": "/data"}
    devices = api.patch(f"{BASE}/shop-web/devices", headers=ADMIN, json={"set": {"data": data}})
    assert devices.status_code == 409 and "data" not in sim.instance("shop-web")["devices"]
    gone = api.post(f"{BASE}/shop-web/delete", json={"confirm": "shop-web"}, headers=ADMIN)
    assert gone.status_code == 409
    assert sim.instance("shop-web") is not None
    assert [a["outcome"] for a in history(api, "shop-web")] == ["refused", "refused",
                                                                "refused", "succeeded"]
    assert api.post(f"{BASE}/shop-web/snapshots", json={"name": "s1"},
                    headers=OPERATOR).status_code == 201


def test_an_instance_that_changes_hands_midway_is_refused_by_the_guard(api, hand, sim,
                                                                       monkeypatch):
    # Read as unmanaged, then a stack claims it before the write: the client's re-read refuses.
    from domains.instances import service
    original = service._target

    def claim_after_reading(incus, project, name):
        target = original(incus, project, name)
        sim.instance("dns")["config"][KEY] = "33333333-3333-4333-8333-333333333333"
        return target
    monkeypatch.setattr(service, "_target", claim_after_reading)
    response = api.post(f"{BASE}/dns/state", json={"action": "stop"}, headers=OPERATOR)
    assert response.status_code == 409
    assert "act through the stack" in response.get_json()["detail"]
    assert sim.instance("dns")["status"] == "Running"
    assert history(api, "dns")[0]["outcome"] == "refused"


# -- the terminal's door ------------------------------------------------------------------------

class FakeWs:
    def __init__(self):
        self.closed = None

    def close(self, reason=None, message=None):
        self.closed = (reason, message)

    def receive(self, timeout=None):
        return None

    def send(self, data):
        pass


@pytest.mark.parametrize("origin,principal,code", [
    ("https://evil.example", Principal("ana@HOME", "admin", "session"), 4403),
    ("https://localhost", None, 4401),
    ("https://localhost", Principal("ana@HOME", "operator", "session"), 4403),
    ("https://localhost", Principal("root@HOME", "admin", "session"), 4403),
])
def test_the_terminal_refuses_before_it_opens_anything(stacks_app, hand, sim, origin,
                                                       principal, code):
    from api.instances_api import instance_terminal
    with stacks_app.test_request_context("/api/v1/instances/default/dns/terminal",
                                         base_url="https://localhost",
                                         headers={"Origin": origin}):
        g.principal = principal
        ws = FakeWs()
        instance_terminal(ws, "default", "dns")
        assert ws.closed[0] == code
    assert not any(c for n, c in sim.execs if n == "dns")


def test_a_shell_that_cannot_start_is_closed_and_recorded(stacks_app, api, hand):
    from api.instances_api import instance_terminal
    with stacks_app.test_request_context("/api/v1/instances/default/dns/terminal",
                                         base_url="https://localhost",
                                         headers={"Origin": "https://localhost"}):
        g.principal = Principal("ana@HOME", "admin", "session")
        ws = FakeWs()
        instance_terminal(ws, "default", "dns")
    assert ws.closed[0] == 4502          # the simulated Incus has no websocket to give
    assert history(api, "dns")[0]["action"] == "terminal"
    assert history(api, "dns")[0]["outcome"] == "failed"


def test_a_stopped_instance_has_no_terminal(stacks_app, hand):
    from api.instances_api import instance_terminal
    hand["status"] = "Stopped"
    with stacks_app.test_request_context("/api/v1/instances/default/dns/terminal",
                                         base_url="https://localhost",
                                         headers={"Origin": "https://localhost"}):
        g.principal = Principal("ana@HOME", "admin", "session")
        ws = FakeWs()
        instance_terminal(ws, "default", "dns")
    assert ws.closed[0] == 4409


@pytest.mark.parametrize("page", ["terminal", "vga"])
def test_a_temporary_copy_has_neither_terminal_nor_console(stacks_app, hand, sim, page):
    """It is started from a backup to see whether it works, and nobody touches it meanwhile."""
    from api import instances_api
    hand["config"] |= {"user.corral.stack": "a-copy", "user.corral.copy": "its-stack"}
    before = len(sim.sent("POST"))
    with stacks_app.test_request_context(f"/api/v1/instances/default/dns/{page}",
                                         base_url="https://localhost",
                                         headers={"Origin": "https://localhost"}):
        g.principal = Principal("ana@HOME", "admin", "session")
        ws = FakeWs()
        getattr(instances_api, f"instance_{page}")(ws, "default", "dns")
    assert ws.closed[0] == 4409 and "temporary copy" in ws.closed[1]
    assert len(sim.sent("POST")) == before


def test_freeze_and_unfreeze(api, hand, sim):
    frozen = api.post(f"{BASE}/dns/state", json={"action": "freeze"}, headers=OPERATOR)
    assert frozen.get_json()["outcome"] == "succeeded"
    assert sim.instance("dns")["status"] == "Frozen"
    api.post(f"{BASE}/dns/state", json={"action": "unfreeze"}, headers=OPERATOR)
    assert sim.instance("dns")["status"] == "Running"


def test_a_console_log_is_text_without_escape_sequences():
    from domains.instances.service import clean_console
    raw = ("\x1b[2J\x1b[001;001H\x1b[0m\x1b[37m\x1b[40mBdsDxe: loading Boot0002\r\n"
           "\x1b]3008;start=7a03;user=root;type=boot\x1b\\[    4.98] systemd[1]: ready\x07\r\n"
           "\x1bP+q6E616D65\x1b\\plain line\n")
    assert clean_console(raw) == ("BdsDxe: loading Boot0002\n[    4.98] systemd[1]: ready\n"
                                  "plain line\n")


def test_activity_merges_instance_actions_and_operations(api, hand, put, plan, apply):
    api.post(f"{BASE}/dns/state", json={"action": "stop"}, headers=OPERATOR)
    put()
    apply(plan()["id"])
    events = api.get("/api/v1/activity", headers=VIEWER).get_json()["events"]
    kinds = [e["kind"] for e in events]
    assert "instance" in kinds and "operation" in kinds
    assert events == sorted(events, key=lambda e: e["at"], reverse=True)
    assert api.get("/api/v1/activity").status_code == 401


# -- creating an unmanaged instance (ADR 0017) -------------------------------------------------

NEW = {"project": "default", "member": "node01", "name": "dns2", "type": "container",
       "image": {"incus": "images:debian/13"},
       "resources": {"cpu": 1, "memory": "512MiB", "disk": "4GiB"}}


def test_creating_an_instance_needs_admin(api):
    assert api.post("/api/v1/instances", json=NEW).status_code == 401
    assert api.post("/api/v1/instances", json=NEW, headers=OPERATOR).status_code == 403


def test_a_created_instance_is_unmanaged_and_built_like_a_stack_s(api, sim):
    response = api.post("/api/v1/instances", json=NEW, headers=ADMIN)
    assert response.status_code == 201, response.get_json()
    assert response.get_json()["outcome"] == "succeeded"
    made = sim.instance("dns2")
    assert not any(k.startswith("user.corral.") for k in made["config"])
    assert made["config"]["limits.memory"] == "512MiB"
    assert made["profiles"] == []
    assert made["devices"]["root"] == {"type": "disk", "path": "/", "pool": "corral",
                                       "size": "4GiB"}
    assert made["devices"]["eth0"]["network"] == "incusbr0"
    assert made["source"]["alias"] == "debian/13"
    shown = api.get(f"{BASE}/dns2", headers=VIEWER).get_json()
    assert shown["managed"] is False
    assert [(a["action"], a["outcome"]) for a in history(api, "dns2")] == [("create", "succeeded")]


def test_a_created_instance_takes_the_manifests_incus_config_and_devices(api, sim):
    incus = {"config": {"security.nesting": "true", "cloud-init.user-data": "#cloud-config\n"},
             "devices": {"web": {"type": "proxy", "listen": "tcp:0.0.0.0:8080",
                                 "connect": "tcp:127.0.0.1:80"}}}
    response = api.post("/api/v1/instances", json={**NEW, "incus": incus}, headers=ADMIN)
    assert response.get_json()["outcome"] == "succeeded", response.get_json()
    made = sim.instance("dns2")
    assert made["config"]["security.nesting"] == "true"
    assert made["config"]["limits.memory"] == "512MiB"
    assert made["devices"]["web"]["listen"] == "tcp:0.0.0.0:8080"
    assert made["devices"]["root"]["pool"] == "corral"


@pytest.mark.parametrize("incus", [
    {"config": {"security.privileged": "true"}}, {"config": {"limits.memory": "8GiB"}},
    {"config": {"user.corral.stack": "x"}}, {"config": {"boot.autostart": True}},
    {"devices": {"root": {"type": "disk", "path": "/", "pool": "other"}}},
    {"devices": {"eth0": {"type": "nic", "network": "lan"}}}, {"devices": {"x": {}}},
])
def test_a_create_refuses_the_incus_keys_a_manifest_refuses(api, sim, incus):
    response = api.post("/api/v1/instances", json={**NEW, "incus": incus}, headers=ADMIN)
    assert response.status_code == 422
    assert sim.instance("dns2") is None


def test_a_vm_is_created_as_the_type_incus_names(api, sim):
    response = api.post("/api/v1/instances", json={**NEW, "type": "vm"}, headers=ADMIN)
    assert response.get_json()["outcome"] == "succeeded"
    assert sim.instance("dns2")["type"] == "virtual-machine"


@pytest.mark.parametrize("change", [
    {"name": "9lives"}, {"name": "Upper"}, {"image": {"incus": "debian/13"}},
    {"resources": {"cpu": 1, "memory": "lots"}}, {"type": "pod"}, {"member": ""},
])
def test_a_create_the_schema_refuses_reaches_no_incus(api, sim, change):
    assert api.post("/api/v1/instances", json={**NEW, **change}, headers=ADMIN).status_code == 422
    assert sim.sent("POST") == []


def test_a_name_taken_in_any_project_is_refused(api, sim, hand):
    response = api.post("/api/v1/instances", json={**NEW, "name": "dns"}, headers=ADMIN)
    assert response.status_code == 409 and sim.sent("POST") == []
    assert history(api, "dns")[0]["outcome"] == "refused"


# -- logs -------------------------------------------------------------------------------------

def test_a_viewer_reads_the_instance_logs_but_never_a_config(api, hand):
    assert api.get(f"{BASE}/dns/logs", headers=VIEWER).get_json() == {"logs": ["lxc.log"]}
    shown = api.get(f"{BASE}/dns/logs/lxc.log", headers=VIEWER).get_json()["log"]
    assert shown == "lxc dns 20261013 WARN start\n"           # escape sequences out
    refused = api.get(f"{BASE}/dns/logs/lxc.conf", headers=VIEWER)
    assert refused.status_code == 404 and "s3cr3t" not in refused.get_data(as_text=True)
    assert api.get(f"{BASE}/dns/logs/qemu.log", headers=VIEWER).status_code == 404


def test_the_instance_shows_the_warnings_about_it(api, hand, sim):
    about = {"uuid": "9a952c32-68b4-4c49-a5d0-d769812440f2", "status": "new", "severity": "low",
             "entity_url": "/1.0/instances/dns", "project": "default", "type": "Proxy"}
    sim.warnings = [about, {**about, "uuid": "0ca7e7de-97a3-4565-8301-9eb4ea48d5b4",
                            "entity_url": "/1.0/instances/edge"}]
    shown = api.get(f"{BASE}/dns", headers=VIEWER).get_json()["warnings"]
    assert [w["uuid"] for w in shown] == [about["uuid"]]
    sim.warnings_error = "boom"
    assert api.get(f"{BASE}/dns", headers=VIEWER).get_json()["warnings"] is None


def test_the_config_keys_come_from_the_running_incus(api, sim):
    keys = api.get("/api/v1/instances/config-keys", headers=VIEWER).get_json()["keys"]
    assert [k["key"] for k in keys] == ["boot.autorestart", "limits.cpu"]      # no volatile.*
    assert keys[1] == {"key": "limits.cpu", "section": "resource-limits", "type": "string",
                       "description": "Which CPUs to expose to the instance",
                       "default": "1 (VMs)", "condition": None, "live": True}


# -- rename, move, copy, rebuild: unmanaged and stopped ----------------------------------------

@pytest.fixture
def stopped(hand):
    hand["status"] = "Stopped"
    return hand


@pytest.fixture
def second_member(sim):
    sim.members.append({**sim.members[0], "server_name": "node02", "roles": []})


@pytest.mark.parametrize("path,body", [
    ("rename", {"name": "dns2"}), ("move", {"member": "node02"}), ("copy", {"name": "dns2"}),
    ("rebuild", {"image": {"incus": "images:debian/13"}, "confirm": "shop-web"}),
])
def test_each_needs_an_admin_and_refuses_a_stacks_instance(api, stacked, path, body):
    assert api.post(f"{BASE}/shop-web/{path}", json=body, headers=OPERATOR).status_code == 403
    refused = api.post(f"{BASE}/shop-web/{path}", json=body, headers=ADMIN)
    assert refused.status_code == 409 and refused.get_json()["title"] == "A stack's instance"


def test_rename_a_stopped_instance(api, stopped, sim):
    assert api.post(f"{BASE}/dns/rename", json={"name": "dns2"}, headers=ADMIN).status_code == 200
    assert sim.instance("dns") is None and sim.instance("dns2") is stopped
    assert history(api, "dns")[0]["detail"] == "to dns2"


def test_rename_refuses_a_running_instance_a_bad_name_and_a_taken_one(api, hand, sim):
    running = api.post(f"{BASE}/dns/rename", json={"name": "dns2"}, headers=ADMIN)
    assert running.status_code == 409 and running.get_json()["title"] == "Stop the instance first"
    hand["status"] = "Stopped"
    sim.add_unmanaged("taken", project="other")
    assert api.post(f"{BASE}/dns/rename", json={"name": "taken"},
                    headers=ADMIN).status_code == 409                   # in any project
    assert api.post(f"{BASE}/dns/rename", json={"name": "Bad_Name"},
                    headers=ADMIN).status_code == 422
    assert sim.instance("dns") is hand


def test_move_to_another_member(api, stopped, sim, second_member):
    moved = api.post(f"{BASE}/dns/move", json={"member": "node02"}, headers=ADMIN)
    assert moved.get_json()["outcome"] == "succeeded", moved.get_json()
    assert stopped["location"] == "node02"
    post = [r for r in sim.sent("POST") if r.url.path == "/1.0/instances/dns"][-1]
    assert post.url.params["target"] == "node02"
    assert api.post(f"{BASE}/dns/move", json={"member": "node02"},
                    headers=ADMIN).status_code == 422                   # already there
    assert api.post(f"{BASE}/dns/move", json={"member": "nope"}, headers=ADMIN).status_code == 422


def test_copy_makes_an_unmanaged_instance(api, hand, sim, second_member):
    copied = api.post(f"{BASE}/dns/copy", json={"name": "dns2", "member": "node02"},
                      headers=ADMIN)
    assert copied.get_json()["outcome"] == "succeeded", copied.get_json()
    twin = sim.instance("dns2")
    assert twin["location"] == "node02" and twin["config"]["limits.memory"] == "256MiB"
    assert not any(k.startswith("user.corral.") for k in twin["config"])
    create = [r for r in sim.sent("POST") if r.url.path == "/1.0/instances"][-1]
    assert json.loads(create.content)["source"] == {"type": "copy", "source": "dns",
                                                    "instance_only": True}


def test_the_client_copies_only_an_unmanaged_instance(stacks_app, stacked, sim):
    from domains.cluster.connection import incus_for, registered_cluster
    from infrastructure.incus import OwnershipError
    with stacks_app.app_context(), incus_for(registered_cluster()) as incus:
        scope = incus.scope("default")
        with pytest.raises(OwnershipError):
            incus.copy_instance(scope, "shop-web", "web2", scope)
    assert sim.instance("web2") is None


def test_rebuild_needs_the_typed_name_a_valid_image_and_a_stop(api, hand, sim):
    body = {"image": {"incus": "images:debian/13"}, "confirm": "dns"}
    assert api.post(f"{BASE}/dns/rebuild", json={**body, "confirm": "x"},
                    headers=ADMIN).status_code == 422
    assert api.post(f"{BASE}/dns/rebuild", json={**body, "image": {"foo": 1}},
                    headers=ADMIN).status_code == 422
    assert api.post(f"{BASE}/dns/rebuild", json=body, headers=ADMIN).status_code == 409
    hand["status"] = "Stopped"
    assert api.post(f"{BASE}/dns/rebuild", json=body, headers=ADMIN).get_json()["outcome"] == \
        "succeeded"
    assert sim.rebuilt == [("dns", {"type": "image", "protocol": "simplestreams",
                                    "server": "https://images.linuxcontainers.org",
                                    "alias": "debian/13"})]


# -- backups ----------------------------------------------------------------------------------

def test_an_operator_backs_up_and_an_admin_downloads(api, hand, sim):
    made = api.post(f"{BASE}/dns/backups", json={"name": "b1", "hours": 2}, headers=OPERATOR)
    assert made.status_code == 201 and made.get_json()["outcome"] == "succeeded"
    shown = api.get(f"{BASE}/dns", headers=VIEWER).get_json()["backups"]
    assert [b["name"] for b in shown] == ["b1"] and shown[0]["expires_at"]
    assert api.get(f"{BASE}/dns/backups/b1/export", headers=OPERATOR).status_code == 403
    download = api.get(f"{BASE}/dns/backups/b1/export", headers=ADMIN)
    assert download.status_code == 200 and download.data.startswith(b"\x1f\x8b")
    assert 'filename="dns-b1.tar.gz"' in download.headers["Content-Disposition"]
    assert api.get(f"{BASE}/dns/backups/nope/export", headers=ADMIN).status_code == 404
    sim.backups[("default", "dns")].append({"name": 'a"b', "created_at": None})
    assert api.get(f"{BASE}/dns/backups/a%22b/export", headers=ADMIN).status_code == 404
    assert api.delete(f"{BASE}/dns/backups/b1", headers=OPERATOR).get_json()["outcome"] == \
        "succeeded"
    assert [a["action"] for a in history(api, "dns")][:3] == [
        "backup-delete", "backup-download", "backup"]


def test_a_backup_needs_a_name_and_a_bounded_expiry(api, hand):
    assert api.post(f"{BASE}/dns/backups", json={"name": "../x"},
                    headers=OPERATOR).status_code == 422
    assert api.post(f"{BASE}/dns/backups", json={"name": "b1", "hours": 0},
                    headers=OPERATOR).status_code == 422
    assert api.post(f"{BASE}/dns/backups", json={"name": "b1", "hours": "24"},
                    headers=OPERATOR).status_code == 422


def test_a_stacks_instance_can_be_backed_up(api, stacked, sim):
    made = api.post(f"{BASE}/shop-web/backups", json={"name": "b1"}, headers=OPERATOR)
    assert made.get_json()["outcome"] == "succeeded"


# -- files ------------------------------------------------------------------------------------

def test_an_admin_browses_and_downloads_any_instances_files(api, stacked, sim):
    files = f"{BASE}/shop-web/files"
    assert api.get(files, query_string={"path": "/etc"}, headers=OPERATOR).status_code == 403
    listing = api.get(files, query_string={"path": "/etc/app"}, headers=ADMIN).get_json()
    assert listing["type"] == "directory" and listing["entries"] == ["config.ini"]
    info = api.get(files, query_string={"path": "/etc/app/config.ini"}, headers=ADMIN).get_json()
    assert (info["type"], info["mode"]) == ("file", "0640") and info["size"] > 0
    download = api.get(f"{files}/content", query_string={"path": "/etc/app/config.ini"},
                       headers=ADMIN)
    assert download.status_code == 200 and b"[db]" in download.data
    assert "filename*=UTF-8''config.ini" in download.headers["Content-Disposition"]
    assert history(api, "shop-web")[0]["action"] == "file-download"
    assert api.get(files, query_string={"path": "/nope"}, headers=ADMIN).status_code == 404
    assert api.get(files, query_string={"path": "etc"}, headers=ADMIN).status_code == 422
    assert api.get(f"{files}/content", query_string={"path": "/etc/app"},
                   headers=ADMIN).status_code == 422                    # a directory


def test_upload_and_delete_only_on_an_unmanaged_instance(api, stacked, hand, sim):
    put = api.put(f"{BASE}/dns/files/content", query_string={"path": "/etc/motd", "mode": "0600"},
                  data=b"hello", headers=ADMIN)
    assert put.get_json()["outcome"] == "succeeded"
    assert sim.files[("default", "dns", "/etc/motd")]["mode"] == "0600"
    refused = api.put(f"{BASE}/shop-web/files/content", query_string={"path": "/etc/motd"},
                      data=b"x", headers=ADMIN)
    assert refused.status_code == 409
    assert api.put(f"{BASE}/dns/files/content", query_string={"path": "/x", "mode": "4755"},
                   data=b"x", headers=ADMIN).status_code == 422
    assert api.delete(f"{BASE}/dns/files", query_string={"path": "/etc/motd"},
                      headers=ADMIN).get_json()["outcome"] == "succeeded"
    assert ("default", "dns", "/etc/motd") not in sim.files
    assert api.delete(f"{BASE}/shop-web/files", query_string={"path": "/etc/app/config.ini"},
                      headers=ADMIN).status_code == 409
    assert ("default", "shop-web", "/etc/app/config.ini") in sim.files


# -- the graphical console (SPICE) ------------------------------------------------------------

@pytest.fixture
def vm(sim):
    sim.add_unmanaged("win")
    sim.instance("win")["type"] = "virtual-machine"
    return sim.instance("win")


ANA = Principal("ana@HOME", "admin", "session")


def _vga(stacks_app, name, principal=ANA, origin="https://localhost", ws=None):
    from api.instances_api import instance_vga
    with stacks_app.test_request_context(f"/api/v1/instances/default/{name}/vga",
                                         base_url="https://localhost",
                                         headers={"Origin": origin}):
        g.principal = principal
        ws = ws or FakeWs()
        instance_vga(ws, "default", name)
    return ws


@pytest.mark.parametrize("origin,principal,code", [
    ("https://evil.example", Principal("ana@HOME", "admin", "session"), 4403),
    ("https://localhost", None, 4401),
    ("https://localhost", Principal("ana@HOME", "operator", "session"), 4403),
])
def test_the_console_refuses_before_it_opens_anything(stacks_app, vm, sim, origin, principal,
                                                      code):
    assert _vga(stacks_app, "win", principal, origin).closed[0] == code
    assert not [r for r in sim.sent("POST") if r.url.path.endswith("/console")]


def test_only_a_running_vm_has_a_graphical_console(stacks_app, vm, hand):
    assert _vga(stacks_app, "dns").closed[0] == 4422                 # a container
    vm["status"] = "Stopped"
    assert _vga(stacks_app, "win").closed[0] == 4409


class Stream:
    """One side of an Incus websocket: what Incus sends once the browser has spoken, then the
    end of output; what it was sent; whether it was closed."""

    def __init__(self, frames=(), wait_for=None):
        self.frames, self.sent, self.closed, self.wait_for = list(frames), [], False, wait_for

    def __iter__(self):
        deadline = time.time() + 2
        while not self.sent and time.time() < deadline:
            time.sleep(0.01)
        if self.wait_for:
            self.wait_for.wait(2)
        yield from self.frames
        yield b""

    def send(self, data):
        self.sent.append(data)

    def close(self):
        self.closed = True


class Browser(FakeWs):
    def __init__(self, inbox=(b"\x01\x02",)):
        super().__init__()
        self.sent, self.inbox = [], list(inbox)

    def receive(self, timeout=None):
        return self.inbox.pop(0) if self.inbox else None

    def send(self, message):
        self.sent.append(message)


def test_the_console_relays_bytes_both_ways(stacks_app, api, vm, sim, monkeypatch):
    from domains.instances import console
    from infrastructure.incus import IncusClient
    sim.hold.add("Showing console")      # a console's operation runs while it is open
    data, control = Stream([b"REDQ\x02\x00"]), Stream()
    monkeypatch.setattr(IncusClient, "operation_websocket",
                        lambda self, op, secret: data if secret == "data-secret" else control)
    ws = _vga(stacks_app, "win", ws=Browser())
    assert ws.sent == [b"REDQ\x02\x00"] and data.sent == [b"\x01\x02"]
    assert data.closed and control.closed and not console._SESSIONS
    assert [a["message"] for a in history(api, "win")][:2] == ["closed", "opened"]


def test_every_spice_channel_joins_one_console(stacks_app, api, vm, sim, monkeypatch):
    import threading

    from domains.instances import console
    from infrastructure.incus import IncusClient
    sim.hold.add("Showing console")
    release = threading.Event()
    streams = []

    def websocket(self, op, secret):
        streams.append((secret, Stream([b"x"], wait_for=release)))
        return streams[-1][1]
    monkeypatch.setattr(IncusClient, "operation_websocket", websocket)
    main = threading.Thread(target=_vga, args=(stacks_app, "win"), kwargs={"ws": Browser()})
    main.start()
    deadline = time.time() + 2
    while not console._SESSIONS and time.time() < deadline:
        time.sleep(0.01)
    display = threading.Thread(target=_vga, args=(stacks_app, "win"), kwargs={"ws": Browser()})
    display.start()
    while len(streams) < 3 and time.time() < deadline:
        time.sleep(0.01)
    release.set()
    main.join(5)
    display.join(5)
    consoles = [r for r in sim.sent("POST") if r.url.path == "/1.0/instances/win/console"]
    assert len(consoles) == 1                                      # one Incus operation
    assert sorted(secret for secret, _ in streams) == ["control-secret", "data-secret",
                                                       "data-secret"]
    assert all(stream.closed for _, stream in streams) and not console._SESSIONS
    assert [a["message"] for a in history(api, "win")] == ["closed", "opened"]
