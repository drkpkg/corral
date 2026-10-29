"""
GPUs (ADR 0018) against a simulated Incus: the manifest's `gpu` field, the plan's check against
the member's cards and every instance that holds one, the holders in the plan's hash, a
standalone instance's GPU, and the hardware page.
"""

import pytest

from tests.domains.stacks.conftest import ADMIN, VIEWER

pytestmark = pytest.mark.postgres
PCI = "0000:01:00.0"
CARD = {"pci_address": PCI, "vendor": "Intel Corporation", "product": "Arc A380",
        "driver": "xe", "drm": {"render_name": "renderD128"},
        "sriov": {"current_vfs": 2, "maximum_vfs": 7},
        "mdev": {"i915-GVTg_V5_4": {"available": 1, "description": "low_gm_size: 128MB"}}}

DESK = """\
apiVersion: corral/v1
kind: Stack
metadata: {name: desk, project: default}
spec:
  placement: {member: node01}
  services:
    vm:
      type: vm
      image: {incus: images:debian/13}
      resources: {cpu: 2, memory: 2GiB, disk: 10GiB}
      gpu: {type: native-context, pci: "0000:01:00.0"}
"""


def _desk(gpu: str, type_: str = "vm") -> str:
    return DESK.replace("type: vm", f"type: {type_}").replace(
        'gpu: {type: native-context, pci: "0000:01:00.0"}', f"gpu: {gpu}")


def _hold(sim, name, gpu: dict, type_="container", status="Running"):
    sim.add_unmanaged(name, status=status)
    instance = sim.instances[("default", name)]
    instance["type"] = type_
    instance["devices"]["gpu"] = {"type": "gpu", **gpu}


@pytest.fixture(autouse=True)
def card(sim):
    sim.gpus = [CARD]


def _refused(put, plan, text) -> list[str]:
    assert put(text, name="desk").status_code in (200, 201)
    return plan(name="desk", expect=409)["problems"]


# -- the manifest -----------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    _desk('{type: native-context, pci: "0000:01:00.0"}', "container"),  # VMs only
    _desk('{type: mig, pci: "0000:01:00.0", mig: MIG-1}', "vm"),       # containers only
    _desk('{type: mdev, pci: "0000:01:00.0"}'),                         # no profile
    _desk('{type: sriov, pci: "0000:01:00.0", mdev: x}'),               # a profile without mdev
    _desk('{type: physical}'),                                           # pci is required
    _desk('{type: physical, pci: "01:00.0"}'),
    _desk('{type: native-context, pci: "0000:01:00.0", gid: 44}'),     # a container's nodes only
    _desk('{type: physical, pci: "0000:01:00.0", mode: "0666"}'),
    _desk('{type: physical, pci: "0000:01:00.0", mode: "666"}', "container"),
])
def test_the_schema_refuses_a_gpu_the_instance_cannot_take(put, text):
    assert put(text, name="desk").status_code == 422


def test_the_gpu_device_name_is_reserved(put):
    text = DESK.replace("      gpu:", "      incus:\n        devices:\n"
                        "          gpu: {type: gpu}\n      gpu:")
    assert put(text, name="desk").status_code == 422


# -- the plan ---------------------------------------------------------------------------------

def test_a_planned_gpu_is_the_device_gpu(put, plan, apply, sim):
    put(DESK, name="desk")
    document = plan(name="desk")
    create = next(a for a in document["actions"] if a["action"] == "create-instance")
    assert "GPU native-context 0000:01:00.0" in create["summary"]
    assert apply(document["id"])["status"] == "completed"
    assert sim.instance("desk-vm")["devices"]["gpu"] == {
        "type": "gpu", "gputype": "native-context", "pci": PCI}


def test_a_containers_gpu_nodes_take_the_group_and_mode(put, plan, apply, sim):
    put(_desk('{type: physical, pci: "0000:01:00.0", gid: 44, mode: "0660"}', "container"),
        name="desk")
    assert apply(plan(name="desk")["id"])["status"] == "completed"
    assert sim.instance("desk-vm")["devices"]["gpu"] == {
        "type": "gpu", "gputype": "physical", "pci": PCI, "gid": "44", "mode": "0660"}


def test_a_card_the_member_does_not_have_is_refused(put, plan):
    problems = _refused(put, plan, _desk('{type: physical, pci: "0000:02:00.0"}'))
    assert "spec.services.vm.gpu: the member has no GPU at 0000:02:00.0" in problems


def test_unreadable_gpus_are_unknown_and_refuse_the_plan(put, plan, sim):
    sim.resources_error = "boom"
    assert any("could not be read" in p and "unknown" in p
               for p in _refused(put, plan, DESK))


def test_a_vm_cannot_take_a_card_a_container_uses(put, plan, sim):
    _hold(sim, "jellyfin", {"pci": PCI})
    problems = _refused(put, plan, _desk(f'{{type: physical, pci: "{PCI}"}}'))
    assert any("a VM takes 0000:01:00.0 whole" in p and "default/jellyfin" in p
               for p in problems)


def test_a_gpu_device_without_pci_counts_on_every_card(put, plan, sim):
    _hold(sim, "transcoder", {}, status="Stopped")      # every card, and stopped still books
    assert any("default/transcoder" in p
               for p in _refused(put, plan, _desk(f'{{type: physical, pci: "{PCI}"}}')))


def test_nothing_shares_a_card_a_vm_holds_whole(put, plan, sim):
    _hold(sim, "gamer", {"pci": PCI, "gputype": "physical"}, type_="virtual-machine")
    problems = _refused(put, plan, _desk(f'{{type: physical, pci: "{PCI}"}}', "container"))
    assert any("held whole by the VM default/gamer" in p for p in problems)


def test_containers_and_native_context_share_a_card(put, plan, sim):
    _hold(sim, "jellyfin", {"pci": PCI})
    put(_desk(f'{{type: physical, pci: "{PCI}"}}', "container"), name="desk")
    plan(name="desk")
    put(DESK, name="desk")
    plan(name="desk")


def test_two_services_cannot_both_take_one_card_whole(put, plan):
    text = DESK.replace("native-context", "physical") + """\
    other:
      type: vm
      image: {incus: images:debian/13}
      resources: {cpu: 1, memory: 1GiB}
      gpu: {type: physical, pci: "0000:01:00.0"}
"""
    assert any("spec.services.vm.gpu" in p and "(this stack) other" in p
               for p in _refused(put, plan, text))


def test_sriov_needs_a_free_virtual_function(put, plan, sim):
    put(_desk(f'{{type: sriov, pci: "{PCI}"}}'), name="desk")
    plan(name="desk")
    for name in ("vf1", "vf2"):
        _hold(sim, name, {"pci": PCI, "gputype": "sriov"}, type_="virtual-machine")
    assert any("all 2 virtual functions" in p
               for p in _refused(put, plan, _desk(f'{{type: sriov, pci: "{PCI}"}}')))


def test_mdev_needs_the_profile_and_one_left(put, plan, sim):
    assert any("offers no mdev profile nvidia-1" in p for p in _refused(
        put, plan, _desk(f'{{type: mdev, pci: "{PCI}", mdev: nvidia-1}}')))
    _hold(sim, "office", {"pci": PCI, "gputype": "mdev", "mdev": "i915-GVTg_V5_4"},
          type_="virtual-machine", status="Stopped")
    assert any("no i915-GVTg_V5_4 profile is left" in p for p in _refused(
        put, plan, _desk(f'{{type: mdev, pci: "{PCI}", mdev: i915-GVTg_V5_4}}')))


def test_native_context_needs_a_render_node(put, plan, sim):
    sim.gpus = [{**CARD, "drm": {}}]
    assert any("no render node" in p for p in _refused(put, plan, DESK))


def test_a_card_taken_after_the_plan_makes_it_stale(put, plan, apply, sim):
    put(_desk(f'{{type: physical, pci: "{PCI}"}}'), name="desk")
    document = plan(name="desk")
    _hold(sim, "jellyfin", {"pci": PCI})
    assert apply(document["id"], expect=409)["title"] in ("Plan is stale", "Plan refused now")
    assert sim.sent("POST") == []


# -- a standalone instance --------------------------------------------------------------------

NEW = {"project": "default", "member": "node01", "name": "decoder", "type": "container",
       "image": {"incus": "images:debian/13"},
       "resources": {"cpu": 1, "memory": "512MiB", "disk": "4GiB"},
       "gpu": {"type": "physical", "pci": PCI}}


def test_a_standalone_instance_takes_a_shared_gpu(api, sim):
    _hold(sim, "jellyfin", {"pci": PCI})
    response = api.post("/api/v1/instances", json=NEW, headers=ADMIN)
    assert response.status_code == 201, response.get_json()
    assert sim.instance("decoder")["devices"]["gpu"] == {
        "type": "gpu", "gputype": "physical", "pci": PCI}


def test_a_standalone_vm_cannot_take_a_card_in_use(api, sim):
    _hold(sim, "jellyfin", {"pci": PCI})
    response = api.post("/api/v1/instances", json={**NEW, "type": "vm"}, headers=ADMIN)
    assert response.status_code == 409
    assert "default/jellyfin" in response.get_json()["detail"]
    assert ("default", "decoder") not in sim.instances


# -- the hardware page ------------------------------------------------------------------------

def test_the_hardware_page_shows_what_each_gpu_offers_and_who_holds_it(api, sim):
    _hold(sim, "jellyfin", {"pci": PCI})
    hardware = api.get("/api/v1/cluster/members/node01/hardware", headers=VIEWER).get_json()
    assert hardware["gpus"] == [{
        "pci": PCI, "vendor": "Intel Corporation", "product": "Arc A380", "driver": "xe",
        "render": "renderD128", "sriov": {"enabled": 2, "maximum": 7},
        "mdev": {"i915-GVTg_V5_4": {"available": 1, "description": "low_gm_size: 128MB"}},
        "holders": [{"instance": "default/jellyfin", "kind": "container", "type": "physical",
                     "running": True}]}]

