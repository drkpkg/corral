"""
One member from the panel against a simulated Incus: roles, what can be edited, the database
roles kept as read, evacuate's typed name and its stack guard (ADR 0008), the record, hardware.
"""

import pytest

from domains.cluster.members import hardware_digest
from tests.domains.stacks.conftest import ADMIN, OPERATOR, VIEWER

pytestmark = pytest.mark.postgres
BASE = "/api/v1/cluster/members/node01"


@pytest.mark.parametrize("method,path", [
    ("patch", ""), ("post", "/state"),
])
def test_every_change_needs_admin(api, method, path):
    assert getattr(api, method)(BASE + path, json={}).status_code == 401
    assert getattr(api, method)(BASE + path, json={}, headers=OPERATOR).status_code == 403


def test_a_viewer_reads_the_member(api):
    shown = api.get(BASE, headers=VIEWER).get_json()
    assert shown["roles"] == ["database-leader", "database"]
    assert shown["scheduler"] == "all" and shown["available_groups"] == ["default", "ssd"]
    assert shown["settable_roles"] == ["event-hub", "ovn-chassis"]
    assert api.get("/api/v1/cluster/members/nope", headers=VIEWER).status_code == 404


def test_an_edit_keeps_the_database_roles_and_other_config(api, sim):
    sim.members[0]["config"] = {"user.note": "rack 2"}
    response = api.patch(BASE, headers=ADMIN, json={
        "description": "the LAN server", "groups": ["default", "ssd"],
        "roles": ["event-hub"], "scheduler": "manual", "failure_domain": "rack2"})
    assert response.status_code == 200, response.get_json()
    sent = sim.member_puts[-1]
    assert sent["roles"] == ["database-leader", "database", "event-hub"]
    assert sent["config"] == {"user.note": "rack 2", "scheduler.instance": "manual"}
    assert sim.requests[-2].headers["If-Match"] == '"m1"'    # the read that decided it
    shown = response.get_json()
    assert shown["description"] == "the LAN server" and shown["scheduler"] == "manual"

    api.patch(BASE, headers=ADMIN, json={"roles": [], "scheduler": "all"})
    assert sim.member_puts[-1]["roles"] == ["database-leader", "database"]
    assert sim.member_puts[-1]["config"] == {"user.note": "rack 2"}

    history = api.get(BASE, headers=VIEWER).get_json()["history"]
    assert [(h["action"], h["outcome"], h["detail"]) for h in history] == [
        ("edit", "succeeded", "scheduler, roles"),
        ("edit", "succeeded", "description, failure_domain, groups, scheduler, roles")]


@pytest.mark.parametrize("change", [
    {"roles": ["database"]}, {"roles": "event-hub"}, {"groups": []}, {"scheduler": "never"},
])
def test_what_incus_decides_or_does_not_know_is_refused(api, sim, change):
    assert api.patch(BASE, headers=ADMIN, json=change).status_code == 422
    assert sim.member_puts == []


def test_an_unknown_group_is_incus_s_refusal_and_recorded(api, sim):
    assert api.patch(BASE, headers=ADMIN, json={"groups": ["gpu"]}).status_code == 502
    history = api.get(BASE, headers=VIEWER).get_json()["history"]
    assert history[0]["outcome"] == "failed" and "gpu" in history[0]["message"]


def test_evacuate_needs_the_name_typed_and_restore_brings_it_back(api, sim):
    refused = api.post(f"{BASE}/state", headers=ADMIN, json={"action": "evacuate"})
    assert refused.status_code == 422 and sim.members[0]["status"] == "Online"
    done = api.post(f"{BASE}/state", headers=ADMIN,
                    json={"action": "evacuate", "confirm": "node01"}).get_json()
    assert done == {"action": "evacuate", "outcome": "succeeded", "message": "evacuate node01"}
    assert sim.members[0]["status"] == "Evacuated"
    assert api.post(f"{BASE}/state", headers=ADMIN,
                    json={"action": "restore"}).get_json()["outcome"] == "succeeded"
    assert sim.members[0]["status"] == "Online"


def test_an_evacuation_that_would_move_a_stack_is_refused(api, sim, put, plan, apply):
    put()
    apply(plan()["id"])
    response = api.post(f"{BASE}/state", headers=ADMIN,
                        json={"action": "evacuate", "mode": "migrate", "confirm": "node01"})
    assert response.status_code == 409 and "shop-db" in response.get_json()["detail"]
    assert sim.members[0]["status"] == "Online"
    assert api.post(f"{BASE}/state", headers=ADMIN, json={
        "action": "evacuate", "mode": "stop", "confirm": "node01"}).get_json()["outcome"] == \
        "succeeded"


def test_an_evacuation_still_running_is_unknown_not_done(api, sim):
    sim.hold.add("Evacuating cluster member")
    answer = api.post(f"{BASE}/state", headers=ADMIN,
                      json={"action": "evacuate", "confirm": "node01"}).get_json()
    assert answer["outcome"] == "unknown"


def test_member_changes_are_in_the_activity(api):
    api.patch(BASE, headers=ADMIN, json={"description": "x"})
    events = api.get("/api/v1/activity", headers=VIEWER).get_json()["events"]
    assert events[0]["kind"] == "member" and events[0]["member"] == "node01"


# -- hardware ---------------------------------------------------------------------------------

# The shape of /1.0/resources as the LAN server answered it (2026-10-13), trimmed.
RESOURCES = {
    "cpu": {"architecture": "x86_64", "total": 16, "sockets": [{
        "name": "AMD Ryzen 7 2700 Eight-Core Processor", "vendor": "AuthenticAMD",
        "frequency": 2540, "frequency_turbo": 3200,
        "cache": [{"level": 3, "type": "Unified", "size": 8388608}],
        "cores": [{"core": i, "threads": [{"id": i}, {"id": i + 8}], "flags": ["avx2"]}
                  for i in range(8)]}]},
    "memory": {"total": 70866960384, "used": 8580874240, "hugepages_total": 0},
    "gpu": {"cards": [{"vendor": "Intel Corporation", "product": "DG2 [Arc A770]",
                       "driver": "i915", "pci_address": "0000:2b:00.0"}]},
    "network": {"cards": [{"vendor": "Realtek", "product": "RTL8111", "driver": "r8169", "ports": [
        {"id": "enp35s0", "address": "30:9c:23:00:00:01", "link_detected": True,
         "link_speed": 1000, "link_duplex": "full"}]}]},
    "storage": {"disks": [
        {"id": "nvme0n1", "type": "nvme", "model": "WD Green SN350 1TB", "size": 1000204886016,
         "rpm": 0, "removable": False, "partitions": [{"id": "nvme0n1p2", "size": 999074824192}]},
        {"id": "sda", "type": "scsi", "model": "ST10000NM0046", "size": 10009952870400, "rpm": 1,
         "partitions": [{"id": "sda1", "size": 10009949765632}]},
        {"id": "sdc", "type": "scsi", "model": "Samsung 870", "size": 500 * 2**30, "rpm": 0,
         "partitions": []},
    ]},
    "system": {"vendor": "Micro-Star", "product": "MS-7A34", "type": "physical",
               "firmware": {"vendor": "AMI", "version": "1.Q8", "date": "05/17/2023"},
               "motherboard": {"product": "B350 TOMAHAWK"}, "chassis": {"type": "Desktop"}},
    "load": {"Average1Min": 1.63, "Average5Min": 1.38, "Average10Min": 1.31, "Processes": 483},
}


def test_the_hardware_digest_says_what_each_disk_is_and_backs():
    digest = hardware_digest(RESOURCES, [{"name": "tank", "source": "/dev/sda1"},
                                         {"name": "default", "source": "/var/lib/incus/disks"}])
    socket = digest["cpu"]["sockets"][0]
    assert (socket["cores"], socket["threads"], digest["cpu"]["threads"]) == (8, 16, 16)
    assert "flags" not in str(digest)
    assert [(d["id"], d["kind"]) for d in digest["disks"]] == [
        ("nvme0n1", "nvme"), ("sda", "hdd"), ("sdc", "ssd")]
    assert digest["disks"][1]["partitions"][0]["pools"] == ["tank"]
    assert digest["network"][0]["speed"] == 1000 and digest["gpus"][0]["driver"] == "i915"
    assert digest["load"]["15m"] == 1.31
    assert digest["system"]["firmware"] == "AMI 1.Q8 05/17/2023"


def test_hardware_from_the_api(api):
    hardware = api.get(f"{BASE}/hardware", headers=VIEWER).get_json()
    assert hardware["status"] == "ok" and hardware["memory"]["total"] == 16 * 2**30
