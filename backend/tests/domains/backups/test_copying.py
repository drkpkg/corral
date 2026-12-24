"""What a temporary copy keeps of its stack's manifest: an allowlist, so what is not known refuses
the copy (ADR 0020, "As built: step 5")."""

import copy

import pytest

from domains.backups import copying, declared
from domains.stacks import manifest

SHOP = """\
apiVersion: corral/v1
kind: Stack
metadata: {name: shop, project: default}
spec:
  placement: {member: node01}
  secrets:
    db-password: {generate: {length: 24}}
  volumes:
    pgdata: {size: 2GiB, backup: true}
    cache: {size: 1GiB}
  services:
    db:
      image: {oci: docker.io/library/postgres:16}
      resources: {cpu: 1, memory: 512MiB, disk: 4GiB}
      env: {PASSWORD: {secret: db-password}, NAME: "${stack.name}"}
      files: [{path: /etc/db.conf, content: "host ${services.db.host}"}]
      mounts:
        - {volume: pgdata, path: /data}
        - {volume: cache, path: /cache}
      probes: {ready: {tcp: {port: 5432}, timeout: 10s}}
"""


@pytest.fixture
def shop():
    normalized, problems = manifest.validate(SHOP)
    assert problems == []
    return normalized


def made(shop, **changes):
    """The copy of the shop with these keys of its service changed."""
    changed = copy.deepcopy(shop)
    changed["spec"]["services"]["db"].update(changes)
    return copying.of(changed, "corral-verify-1")


def test_a_copy_keeps_what_the_data_needs(shop):
    before = copy.deepcopy(shop)
    found = copying.of(shop, "corral-verify-1")
    assert found.problems == () and shop == before
    assert found.manifest["metadata"] == {"name": "corral-verify-1", "project": "default"}
    service, original = found.manifest["spec"]["services"]["db"], shop["spec"]["services"]["db"]
    for key in ("image", "resources", "env", "files", "mounts", "probes"):
        assert service[key] == original[key], key
    assert found.manifest["spec"]["placement"] == {}        # the member is the stack's own
    assert copying.restored(found.manifest) == ["pgdata"]
    assert [d for d in found.dropped if "cache" in d and "empty" in d]


INCUS = "incus"


@pytest.mark.parametrize("changes, dropped", [
    ({"routes": [{"host": "shop.home", "port": 80}]}, "its routes"),
    ({"probes": {"ready": {"exec": ["true"], "timeout": "5s"},
                 "live": {"exec": ["true"], "timeout": "5s"}}}, "its live probe"),
    ({"egress": {"allow": []}}, "its egress rules"),
    ({"update": "blue-green"}, None),
    ({INCUS: {"devices": {"ssh": {"type": "proxy", "listen": "tcp:0.0.0.0:22",
                                  "connect": "tcp:127.0.0.1:22"}}}}, "proxy ssh"),
    ({INCUS: {"devices": {"ssh": {"type": "proxy", "bind": "host"}}}}, "proxy ssh"),
    ({INCUS: {"config": {"boot.autostart": "true"}}}, "boot.autostart"),
    ({INCUS: {"config": {"snapshots.schedule": "@daily"}}}, "snapshots.schedule"),
    ({INCUS: {"config": {"security.protection.delete": "true"}}}, "security.protection.delete"),
    ({INCUS: {"config": {"cloud-init.user-data": "#cloud-config"}}}, "cloud-init runs again"),
])
def test_what_would_reach_the_member_is_left_out_and_said(shop, changes, dropped):
    found = made(shop, **changes)
    assert found.problems == ()
    assert dropped is None or any(dropped in line for line in found.dropped), found.dropped
    service = found.manifest["spec"]["services"]["db"]
    left = set(changes) - {"probes", INCUS}
    assert not left & set(service) and "live" not in service.get("probes", {})
    assert "devices" not in service.get(INCUS, {})
    kept = service.get(INCUS, {}).get("config", {})
    assert set(kept) <= {"cloud-init.user-data"}


@pytest.mark.parametrize("key", [
    "limits.processes", "security.nesting", "security.secureboot", "security.syscalls.deny",
    "linux.sysctl.net.core.somaxconn", "user.note", "oci.entrypoint"])
def test_what_changes_only_the_instance_is_kept(shop, key):
    found = made(shop, incus={"config": {key: "1"}})
    assert found.problems == ()
    assert found.manifest["spec"]["services"]["db"][INCUS] == {"config": {key: "1"}}


@pytest.mark.parametrize("changes, why", [
    ({"gpu": {"type": "physical", "pci": "0000:03:00.0"}}, "GPU"),
    ({"tunnel": True}, "declares tunnel"),
    ({INCUS: {"config": {"raw.lxc": "lxc.net.0.type = none"}}}, "raw.lxc"),
    ({INCUS: {"config": {"raw.qemu": "-nic user"}}}, "raw.qemu"),
    ({INCUS: {"config": {"security.privileged": "true"}}}, "security.privileged"),
    ({INCUS: {"config": {"network.new": "x"}}}, "network.new"),
    ({INCUS: {"devices": {"lan": {"type": "nic", "nictype": "macvlan"}}}}, "device lan (nic)"),
    ({INCUS: {"devices": {"media": {"type": "disk", "source": "/srv", "path": "/srv"}}}},
     "device media (disk)"),
    ({INCUS: {"devices": {"stick": {"type": "usb"}}}}, "device stick (usb)"),
    ({INCUS: {"devices": {"out": {"type": "proxy", "bind": "instance"}}}}, "bind=instance"),
])
def test_what_is_not_known_to_be_closed_refuses_the_copy(shop, changes, why):
    (problem,) = made(shop, **changes).problems
    assert why in problem


def test_a_fixed_address_is_refused_where_it_would_still_be_used(shop):
    (problem,) = made(shop, env={"PEER": "${services.db.ipv4}"}).problems
    assert "services.db.ipv4" in problem
    # In a proxy that is left out it means nothing any more.
    assert made(shop, incus={"devices": {"web": {
        "type": "proxy", "connect": "tcp:${services.db.ipv4}:80"}}}).problems == ()


def test_a_volume_that_no_probe_says_anything_of_refuses_the_copy(shop):
    (problem,) = made(shop, probes={}).problems
    assert "pgdata" in problem and "ready probe" in problem
    assert made(shop, mounts=[{"volume": "pgdata", "path": "/data"}]).problems == ()
    (problem,) = made(shop, mounts=[{"volume": "cache", "path": "/cache"}]).problems
    assert "pgdata" in problem


def test_a_copy_answers_to_the_name_its_data_knows():
    assert copying.values({"stack.name": "corral-verify-1", "services.db.host": "h"}, "shop") == {
        "stack.name": "shop", "services.db.host": "h"}


def test_a_plan_says_what_a_copy_goes_without(shop):
    def notes(normalized):
        (note,) = declared._copy_notes(normalized)
        return note
    assert "the temporary copy is made without" in notes(shop) and "cache" in notes(shop)
    shop["spec"]["services"]["db"]["gpu"] = {"type": "physical", "pci": "0000:03:00.0"}
    assert "cannot be copied in isolation" in notes(shop) and "GPU" in notes(shop)
    assert "stay at readable" in notes(shop)
