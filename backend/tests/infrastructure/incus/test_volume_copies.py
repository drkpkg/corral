"""What a backup asks of the client (ADR 0020): snapshot, copy and export a volume, all guarded."""

import httpx
import pytest

from domains.backups import archive
from infrastructure.incus import IncusClient, Owner, OwnershipError
from infrastructure.incus.ownership import BACKUP_KEY, STACK_KEY
from tests.infrastructure.incus.simulated import SimulatedIncus

STACK, OTHER = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
OWNER = Owner(STACK, 3, volume="data")
COPIER = Owner(STACK, 3, backup="b1")


@pytest.fixture
def sim():
    return SimulatedIncus()


@pytest.fixture
def incus(sim):
    return IncusClient(["https://192.0.2.10:8443"], client_cert="", client_key="",
                       server_cert="", transport=httpx.MockTransport(sim))


@pytest.fixture
def scope(incus, sim):
    scope = incus.scope("default", target="node01")
    incus.create_volume(scope, OWNER, "corral", "shop-data", size="2GiB")
    sim.volumes[("default", "corral", "shop-data")]["data"] = b"rows"
    sim.volumes[("default", "corral", "stray")] = {"config": {}}
    return scope


def copied(incus, scope, sim):
    incus.snapshot_volume(scope, OWNER, "corral", "shop-data", "s1")
    incus.copy_volume_snapshot(scope, COPIER, "corral", "shop-data", "s1", "copy-1")
    return sim.volumes[("default", "corral", "copy-1")]


def test_a_copy_has_the_backups_keys_and_not_the_volumes(incus, scope, sim):
    copy = copied(incus, scope, sim)
    assert copy["data"] == b"rows"
    assert copy["config"][STACK_KEY] == STACK and copy["config"][BACKUP_KEY] == "b1"
    assert "user.corral.volume" not in copy["config"] and copy["config"]["size"] == "2GiB"
    assert incus.volume_snapshots(scope, "corral", "shop-data") == ["s1"]


def test_the_export_is_the_whole_archive(incus, scope, sim):
    copied(incus, scope, sim)
    whole = archive.copy(incus.export_volume(scope, COPIER, "corral", "copy-1"))
    assert whole.bytes > 1024
    sim.cut_export = True
    with pytest.raises(archive.BrokenArchive):
        archive.copy(incus.export_volume(scope, COPIER, "corral", "copy-1"))


@pytest.mark.parametrize("owner, volume", [
    (Owner(OTHER, 1), "shop-data"),             # another stack's
    (Owner(STACK, 3), "stray"),                 # nobody's
])
def test_every_call_refuses_a_volume_that_is_not_the_stacks(incus, scope, sim, owner, volume):
    incus.snapshot_volume(scope, OWNER, "corral", "shop-data", "s1")
    sim.volumes[("default", "corral", "stray")]["snapshots"] = {"s1": b""}
    before = len(sim.requests)
    for call in (
        lambda: incus.snapshot_volume(scope, owner, "corral", volume, "s2"),
        lambda: incus.delete_volume_snapshot(scope, owner, "corral", volume, "s1"),
        lambda: incus.copy_volume_snapshot(scope, owner, "corral", volume, "s1", "copy-2"),
        lambda: list(incus.export_volume(scope, owner, "corral", volume)),
    ):
        with pytest.raises(OwnershipError):
            call()
    assert {r.method for r in sim.requests[before:]} == {"GET"}


def test_a_backup_reaches_only_its_own_copies(incus, scope, sim):
    """Its owner names the backup, so the stack's volume and another backup's copy are refused."""
    copied(incus, scope, sim)
    for name in ("shop-data", "copy-1"):
        with pytest.raises(OwnershipError, match="not a copy made by backup b2"):
            incus.delete_volume(scope, Owner(STACK, 3, backup="b2"), "corral", name)
        with pytest.raises(OwnershipError):
            list(incus.export_volume(scope, Owner(STACK, 3, backup="b2"), "corral", name))
    with pytest.raises(OwnershipError, match="not a copy"):
        incus.delete_volume(scope, COPIER, "corral", "shop-data")
    assert sim.sent("DELETE") == []
    incus.delete_volume(scope, COPIER, "corral", "copy-1")
    assert ("default", "corral", "copy-1") not in sim.volumes
