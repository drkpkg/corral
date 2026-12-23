"""
The Incus client against a real lab member (PLAN 1.3). Run with `make test-lab`, which sets
CORRAL_LAB_INCUS_URL and CORRAL_LAB_CREDS (a directory with client.crt, client.key and the
member's server.crt) and makes a missing lab a failure instead of a skip.
"""

import base64
import json
import os
import pathlib
import time
import uuid

import pytest

from infrastructure.incus import IncusClient, Outcome, Owner, OwnershipError, ScopeError, extensions

URL = os.environ.get("CORRAL_LAB_INCUS_URL")
# The pools the tests use. corral-lab-2 has `default` (disk) and `looppool`; a member set up by
# corral-setup has only its stack pool, `corral`, which is a loop pool.
POOL = os.environ.get("CORRAL_LAB_POOL", "default")
LOOP_POOL = os.environ.get("CORRAL_LAB_LOOP_POOL", "looppool")
# corral-lab-2's hand-made objects (dirpool, gb-like): absent on a member set up by corral-setup.
LAB2_OBJECTS = os.environ.get("CORRAL_LAB_OBJECTS", "lab-2") == "lab-2"
CREDS = pathlib.Path(os.environ.get("CORRAL_LAB_CREDS", "~/.config/corral-lab")).expanduser()
IMAGE = {"type": "image", "protocol": "simplestreams",
         "server": "https://images.linuxcontainers.org", "alias": "debian/13"}

pytestmark = pytest.mark.incus_lab
if not URL:
    if os.environ.get("CORRAL_LAB_REQUIRED"):
        raise RuntimeError("CORRAL_LAB_INCUS_URL is not set")
    pytest.skip("no lab (make test-lab)", allow_module_level=True)


@pytest.fixture(scope="module")
def incus():
    client = IncusClient([URL], client_cert=(CREDS / "client.crt").read_text(),
                         client_key=(CREDS / "client.key").read_text(),
                         server_cert=(CREDS / "server.crt").read_text(), timeout=60)
    yield client
    client.close()


@pytest.fixture
def stack():
    return str(uuid.uuid4())


def _name(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:6]}"


def test_the_pinned_certificate_is_trusted(incus):
    info = incus.server()
    assert info["auth"] == "trusted"
    assert info["environment"]["server_clustered"] is True


def test_the_lab_has_every_required_extension_and_reads_its_warnings(incus):
    assert extensions.missing(incus.server()) == []
    for warning in incus.warnings():
        assert {"uuid", "status", "severity", "entity_url"} <= warning.keys()


def test_unknown_project_and_member_are_refused(incus):
    with pytest.raises(ScopeError):
        incus.scope("nope")
    member = incus.members()[0]["server_name"]
    incus.scope("default", target=member)
    with pytest.raises(ScopeError):
        incus.scope("default", target="nope")


def test_a_stack_lifecycle_with_the_guard_in_the_way(incus, stack):
    # One member, as corral does: untargeted, the volume and the instance may land on two.
    scope = incus.scope("default", target=incus.members()[0]["server_name"])
    volume, web = _name("lab-data"), _name("lab-web")
    data_owner = Owner(stack=stack, revision=1, volume="data")
    web_owner = Owner(stack=stack, revision=1, service="web")
    stranger = Owner(stack=str(uuid.uuid4()), revision=1, service="web")

    incus.create_volume(scope, data_owner, POOL, volume, size="64MiB")
    try:
        operation = incus.create_instance(
            scope, web_owner, web, source=IMAGE, config={"limits.memory": "128MiB"},
            devices={"data": {"type": "disk", "pool": POOL, "source": volume,
                              "path": "/data"}})
        assert incus.wait(operation, timeout=120).outcome is Outcome.SUCCESS
        created = incus.get_instance(scope, web)
        assert created.config["user.corral.stack"] == stack
        assert created.config["user.corral.service"] == "web"

        with pytest.raises(OwnershipError):
            incus.delete_instance(scope, stranger, web)
        assert incus.find_instance(scope, web) is not None

        start = incus.change_instance_state(scope, web_owner, web, "start")
        assert incus.wait(start, timeout=60).outcome is Outcome.SUCCESS
        incus.update_instance_config(scope, web_owner, web, {"limits.memory": "192MiB"})
        assert incus.get_instance(scope, web).config["limits.memory"] == "192MiB"
        stop = incus.change_instance_state(scope, web_owner, web, "stop", force=True)
        assert incus.wait(stop, timeout=60).outcome is Outcome.SUCCESS

        delete = incus.delete_instance(scope, web_owner, web)
        assert incus.wait(delete, timeout=60).outcome is Outcome.SUCCESS
        assert incus.find_instance(scope, web) is None
    finally:
        if incus.find_instance(scope, web):
            incus.wait(incus.change_instance_state(scope, web_owner, web, "stop", force=True), 60)
            incus.wait(incus.delete_instance(scope, web_owner, web), 60)
        incus.delete_volume(scope, data_owner, POOL, volume)
    assert incus.find_volume(scope, POOL, volume) is None


def test_an_unmanaged_instance_is_refused(incus, stack):
    scope = incus.scope("default")
    name = _name("lab-hand")
    # Made the way an operator would, without corral's keys.
    response = incus._request("POST", "/1.0/instances", scope=scope,
                              json={"name": name, "type": "container", "source": IMAGE})
    operation = response.json()["operation"]
    incus._request("GET", f"{operation}/wait", params={"timeout": 120})
    try:
        with pytest.raises(OwnershipError, match="unmanaged"):
            incus.delete_instance(scope, Owner(stack=stack, revision=1, service="x"), name)
        assert incus.find_instance(scope, name) is not None
    finally:
        incus._request("DELETE", f"/1.0/instances/{name}", scope=scope)


def test_a_finished_operation_vanishes_and_reads_as_unknown(incus, stack):
    scope = incus.scope("default")
    owner = Owner(stack=stack, revision=1, service="op")
    name = _name("lab-op")
    operation = incus.create_instance(scope, owner, name, source=IMAGE)
    assert incus.wait(operation, timeout=120).outcome is Outcome.SUCCESS
    time.sleep(10)
    late = incus.wait(operation, timeout=5)
    assert late.outcome is Outcome.VANISHED
    assert not late.outcome.settled
    incus.wait(incus.delete_instance(scope, owner, name), timeout=60)


@pytest.mark.skipif(not LAB2_OBJECTS, reason="needs corral-lab-2's hand-made pools and instance")
def test_the_cluster_domain_reads_the_lab(incus):
    from domains.cluster import observation
    members = observation.members(incus)
    assert members["status"] == "ok" and members["quorum"]["voters"] == 1
    pools = {p["pool"]: p for p in observation.pools(incus)["pools"]}
    assert pools["dirpool"]["kind"] == "dir" and pools["dirpool"]["quota_enforced"] is False
    assert pools["looppool"]["kind"] == "loop"
    assert pools["default"]["kind"] == "disk"
    inventory = observation.inventory(incus)
    assert inventory["status"] == "ok"
    assert any(i["name"] == "gb-like" and not i["managed"] for i in inventory["instances"])


def test_a_custom_volume_state_is_read_on_every_member(incus, stack):
    """Through another member, Incus answers 404 for a custom volume's state whatever
    `?target=` says (gb and Rocket, 2026-11-04). It needs two members to mean anything."""
    owner = Owner(stack=stack, revision=1, service="lab")
    for member in incus.members():
        scope = incus.scope("default", target=member["server_name"])
        name = _name("lab-state")
        incus.create_volume(scope, owner, POOL, name, size="1GiB")
        try:
            state = incus.volume_state(scope, POOL, "custom", name)
            assert state["usage"]["total"] == 2**30
        finally:
            incus.delete_volume(scope, owner, POOL, name)


def test_a_loop_pool_grows_and_never_shrinks(incus):
    from domains.cluster.sizes import format_size, parse_size
    from infrastructure.incus import IncusError
    member = incus.member_scope(incus.members()[0]["server_name"])
    before = incus.pool(member, LOOP_POOL)
    grown = format_size(parse_size(before.config["size"]) + 2**30)
    incus.set_pool_size(member, LOOP_POOL, grown, before.etag)
    after = incus.pool(member, LOOP_POOL)
    assert after.config["size"] == grown
    with pytest.raises(IncusError, match="cannot be shrunk"):
        incus.set_pool_size(member, LOOP_POOL, before.config["size"], after.etag)


def test_files_exec_state_and_profiles_on_a_running_instance(incus, stack):
    """What a stack's steps use (PLAN 2.3): no profile, a file written before the start, exec
    with its exit code, and the address from the state."""
    scope = incus.scope("default")
    owner = Owner(stack=stack, revision=1, service="probe")
    stranger = Owner(stack=str(uuid.uuid4()), revision=1, service="probe")
    name = _name("lab-files")
    network = next(n["name"] for n in incus._call("GET", "/1.0/networks", scope=scope,
                                                  params={"recursion": 1}).data
                   if n.get("managed") and n.get("type") == "bridge")
    assert incus.network(scope, network).data["type"] == "bridge"
    devices = {"root": {"type": "disk", "path": "/", "pool": POOL, "size": "2GiB"},
               "eth0": {"type": "nic", "name": "eth0", "network": network}}
    operation = incus.create_instance(scope, owner, name, source=IMAGE, devices=devices,
                                      profiles=[], config={"limits.memory": "128MiB"})
    assert incus.wait(operation, timeout=180).outcome is Outcome.SUCCESS
    try:
        assert incus.get_instance(scope, name).data["profiles"] == []
        incus.push_file(scope, owner, name, "/etc/corral-lab.conf", b"secret = s3cr3t\n",
                        mode="0640", uid=0, gid=0)
        with pytest.raises(OwnershipError):
            incus.push_file(scope, stranger, name, "/etc/corral-lab.conf", b"x")
        start = incus.change_instance_state(scope, owner, name, "start")
        assert incus.wait(start, timeout=60).outcome is Outcome.SUCCESS
        ok = incus.wait(incus.exec(scope, owner, name, ["grep", "-q", "s3cr3t",
                                                        "/etc/corral-lab.conf"]), timeout=30)
        assert (ok.outcome, ok.metadata.get("return")) == (Outcome.SUCCESS, 0)
        mode = incus.wait(incus.exec(scope, owner, name, ["sh", "-c",
                                     "test $(stat -c %a /etc/corral-lab.conf) = 640"]), 30)
        assert mode.metadata.get("return") == 0
        no = incus.wait(incus.exec(scope, owner, name, ["false"]), timeout=30)
        assert (no.outcome, no.metadata.get("return")) == (Outcome.SUCCESS, 1)
        missing = incus.wait(incus.exec(scope, owner, name, ["no-such-command"]), timeout=30)
        print("exec of a missing command:", missing.outcome, missing.error, missing.metadata)
        assert missing.outcome is not Outcome.SUCCESS or missing.metadata.get("return") != 0
        addresses = []
        for _ in range(30):
            state = incus.instance_state(scope, name)
            addresses = [a["address"] for a in state["network"]["eth0"]["addresses"]
                         if a["family"] == "inet" and a["scope"] == "global"]
            if addresses:
                break
            time.sleep(1)
        assert addresses, state["network"]
        assert "lxc.log" in incus.instance_logs(scope, name)
        assert isinstance(incus.instance_log(scope, name, "lxc.log"), str)
    finally:
        incus.wait(incus.change_instance_state(scope, owner, name, "stop", force=True), 60)
        incus.wait(incus.delete_instance(scope, owner, name), 60)


def test_a_join_token_is_listed_until_it_is_revoked(incus):
    name = f"lab-join-{uuid.uuid4().hex[:8]}"
    token = incus.create_join_token(name)
    try:
        payload = json.loads(base64.b64decode(token.token))
        assert payload["server_name"] == name and payload["secret"]
        assert name in [p["name"] for p in incus.join_tokens()]
    finally:
        assert incus.revoke_join_token(name) is True
    assert name not in [p["name"] for p in incus.join_tokens()]


def test_an_image_is_pulled_ahead_of_a_create_and_deleted(incus):
    scope = incus.scope("default")
    before = {i["fingerprint"] for i in incus.images(scope)}
    source = {**IMAGE, "alias": "alpine/3.22"}
    result = incus.wait(incus.pull_image(scope, source, "container"), 300)
    assert result.outcome is Outcome.SUCCESS, result.error
    pulled = [i for i in incus.images(scope)
              if (i.get("update_source") or {}).get("alias") == "alpine/3.22"
              and i["type"] == "container"]
    assert pulled and pulled[0]["auto_update"] is True
    if pulled[0]["fingerprint"] not in before:
        assert pulled[0]["cached"] is False
        result = incus.wait(incus.delete_image(scope, pulled[0]["fingerprint"]), 60)
        assert result.outcome is Outcome.SUCCESS, result.error


def test_a_volume_is_snapshotted_copied_and_exported_whole_on_every_member(incus, stack):
    """What a backup does (ADR 0020). The export of a member is asked through whichever address
    the client has, so with two members one of them is read through the other."""
    from domains.backups import archive
    from infrastructure.incus.ownership import BACKUP_KEY, STACK_KEY
    owner, copier = Owner(stack=stack, revision=1, volume="data"), Owner(
        stack=stack, revision=1, backup="lab")
    for member in incus.members():
        scope = incus.scope("default", target=member["server_name"])
        name, copy = _name("lab-vol"), _name("lab-copy")
        incus.create_volume(scope, owner, POOL, name, size="64MiB")
        try:
            assert incus.wait(incus.snapshot_volume(scope, owner, POOL, name, "s1"),
                              60).outcome is Outcome.SUCCESS
            assert incus.volume_snapshots(scope, POOL, name) == ["s1"]
            assert incus.wait(incus.copy_volume_snapshot(scope, copier, POOL, name, "s1", copy),
                              120).outcome is Outcome.SUCCESS
            config = incus.get_volume(scope, POOL, copy).config
            assert config[STACK_KEY] == stack and config[BACKUP_KEY] == "lab"
            assert "user.corral.volume" not in config
            assert archive.copy(incus.export_volume(scope, copier, POOL, copy)).bytes > 1024
            with pytest.raises(OwnershipError):
                incus.delete_volume(scope, Owner(stack=stack, revision=1, backup="other"),
                                    POOL, copy)
            assert incus.wait(incus.delete_volume_snapshot(scope, owner, POOL, name, "s1"),
                              60).outcome is Outcome.SUCCESS
        finally:
            if incus.find_volume(scope, POOL, copy) is not None:
                incus.delete_volume(scope, copier, POOL, copy)
            incus.delete_volume(scope, owner, POOL, name)
