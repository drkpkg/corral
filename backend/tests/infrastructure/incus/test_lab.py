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

from infrastructure.incus import (
    IncusClient,
    IncusError,
    Outcome,
    Owner,
    OwnershipError,
    ScopeError,
    extensions,
    global_addresses,
)
from infrastructure.incus.ownership import ROLE_KEY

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


def test_an_ephemeral_instance_goes_as_it_stops_and_its_commands_with_it(incus, stack):
    """On each member: the temporary copies of a backup's verification depend on it."""
    owner = Owner(stack=stack, revision=1, service="temp")
    for member in incus.members():
        scope = incus.scope("default", target=member["server_name"])
        name = _name("lab-temp")
        made = incus.create_instance(scope, owner, name, source=IMAGE, ephemeral=True)
        assert incus.wait(made, timeout=120).outcome is Outcome.SUCCESS
        try:
            assert incus.get_instance(scope, name).data["ephemeral"] is True
            started = incus.change_instance_state(scope, owner, name, "start")
            assert incus.wait(started, timeout=60).outcome is Outcome.SUCCESS
            command = incus.exec(scope, owner, name, ["sleep", "600"])
            assert incus.find_operation(command.path).is_exec
            assert [found.id for found in incus.running_on(scope, [name], [])
                    if found.is_exec] == [command.id]
            stopped = incus.change_instance_state(scope, owner, name, "stop", force=True)
            assert incus.wait(stopped, timeout=60).outcome is Outcome.SUCCESS
            assert incus.find_instance(scope, name) is None
            assert incus.wait(command, timeout=20).outcome is not Outcome.TIMED_OUT
            assert incus.running_on(scope, [name], []) == []
        finally:
            if incus.find_instance(scope, name):
                incus.wait(incus.change_instance_state(scope, owner, name, "stop", force=True), 60)
    time.sleep(10)
    assert incus.find_operation(command.path) is None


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
                   if n.get("managed") and n.get("type") == "bridge"
                   and ROLE_KEY not in n["config"])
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


def test_a_restores_volume_is_imported_cut_renamed_and_retagged_on_every_member(incus, stack):
    """What a restore does (ADR 0020, "As built: step 3"): a volume from the archive of an
    export, under the restore's keys; an upload whose body stops; the two renames; the retag."""
    from domains.backups import archive, rewrite
    from infrastructure.incus import PreconditionFailed
    from infrastructure.incus.ownership import PREFIX, REPLACED_KEY, RESTORE_KEY
    current = Owner(stack=stack, revision=1, volume="data")
    copier = Owner(stack=stack, revision=1, backup="lab")
    arriving = Owner(stack=stack, revision=2, restore="lab-r", role="data")
    aside = Owner(stack=stack, revision=1, replaced="lab-r", role="data")
    for member in incus.members():
        scope = incus.scope("default", target=member["server_name"])
        name, copy, incoming, kept = (_name(p) for p in ("lab-vol", "lab-copy", "lab-in",
                                                       "lab-kept"))
        # A member's own server keys, where `storage.backups_volume` would be, are that member's.
        own = incus.server_config(incus.member_scope(member["server_name"]))
        assert own["cluster.https_address"] in member["url"]
        incus.create_volume(scope, current, POOL, name, size="64MiB")
        try:
            assert incus.wait(incus.snapshot_volume(scope, current, POOL, name, "s1"),
                              60).outcome is Outcome.SUCCESS
            assert incus.wait(incus.copy_volume_snapshot(scope, copier, POOL, name, "s1", copy),
                              120).outcome is Outcome.SUCCESS
            chunks = list(incus.export_volume(scope, copier, POOL, copy))
            incus.delete_volume(scope, copier, POOL, copy)
            assert incus.wait(incus.delete_volume_snapshot(scope, current, POOL, name, "s1"),
                              60).outcome is Outcome.SUCCESS
            expected = archive.copy(iter(chunks))

            def body(keys, chunks=chunks, incoming=incoming, expected=expected):
                return rewrite.stream(iter(chunks), lambda text: rewrite.index(
                    text, name=incoming, keys=keys, size="32MiB", idmap=None), expected)

            def stops(keys, body=body):
                """All of the archive but its end, as when the backup's tool fails late."""
                pieces = list(body(keys))
                yield from pieces[:-1]
                raise archive.BrokenArchive("cut on purpose")

            # A body that stops closes the connection, and Incus makes nothing of it.
            with pytest.raises(archive.BrokenArchive):
                incus.import_volume(scope, arriving, POOL, incoming, stops)
            time.sleep(2)
            assert incus.find_volume(scope, POOL, incoming) is None

            operation = incus.import_volume(scope, arriving, POOL, incoming, body)
            assert operation.description == "Restoring custom volume backup"
            assert incus.wait(operation, 120).outcome is Outcome.SUCCESS
            assert incus.find_volume_import(scope, POOL, incoming) is None      # it has ended
            made = incus.get_volume(scope, POOL, incoming).config
            assert {k: v for k, v in made.items() if k.startswith(PREFIX)} == arriving.keys()
            assert made["size"] == "32MiB"          # the index's, not the source's
            with pytest.raises(OwnershipError):     # nothing is imported over a name in use
                incus.import_volume(scope, arriving, POOL, name, body)

            # The swap: the current volume aside, the imported one under its name.
            incus.rename_volume(scope, current, POOL, name, kept)
            incus.rename_volume(scope, arriving, POOL, incoming, name)
            assert incus.find_volume(scope, POOL, incoming) is None
            with pytest.raises(OwnershipError):     # exact: the kept name still holds `current`
                incus.retag_volume(scope, arriving, POOL, kept, aside)
            incus.retag_volume(scope, current, POOL, kept, aside)
            incus.retag_volume(scope, arriving, POOL, name, current)
            kept_config = incus.get_volume(scope, POOL, kept).config
            assert kept_config[REPLACED_KEY] == "lab-r" and "user.corral.volume" not in kept_config
            assert kept_config["size"] == "64MiB"   # what is not corral's goes back as read
            placed = incus.get_volume(scope, POOL, name).config
            assert placed["user.corral.volume"] == "data" and RESTORE_KEY not in placed

            # A write with the ETag of an older read is refused (what makes a retag atomic).
            path = incus._volume_path(POOL, name)
            with pytest.raises(PreconditionFailed):
                incus._call("PUT", path, scope=scope, headers={"If-Match": "stale"},
                            json={"config": dict(placed), "description": ""})
        finally:
            for volume, owners in ((copy, [copier]), (incoming, [arriving]),
                                   (kept, [aside, current]), (name, [current, arriving])):
                found = incus.find_volume(scope, POOL, volume)
                for owner in owners if found is not None else []:
                    try:
                        incus.delete_volume(scope, owner, POOL, volume)
                        break
                    except OwnershipError:
                        continue


BIG = 700 << 20     # Incus extracts this much for over a second on the lab's members


def test_a_running_import_is_found_by_its_volume_and_holds_a_delete_until_it_ends(incus, stack):
    """An import that no step recorded (ADR 0020, "As built: step 3"). While Incus extracts it,
    its operation is found by the volume it names, on that member alone. A delete sent meanwhile
    removes the volume once Incus has unpacked it, and the import still ends well: so an import
    that ended well is believed only after its volume is read. The operation can stay listed
    for a moment after the delete was answered (2 of 32 on the lab), so that order is not
    asserted."""
    import tarfile

    from domains.backups import archive, rewrite
    current = Owner(stack=stack, revision=1, volume="data")
    copier = Owner(stack=stack, revision=1, backup="lab")
    arriving = Owner(stack=stack, revision=1, restore="lab-r", role="data")
    members = [member["server_name"] for member in incus.members()]
    late = f"the import ended before it was looked for: BIG ({BIG} bytes) is too small here"
    for member in members:
        scope = incus.scope("default", target=member)
        name, copy, first, second = (_name(p) for p in ("lab-vol", "lab-copy", "lab-in", "lab-in"))
        incus.create_volume(scope, current, POOL, name, size="64MiB")
        try:
            assert incus.wait(incus.snapshot_volume(scope, current, POOL, name, "s1"),
                              60).outcome is Outcome.SUCCESS
            assert incus.wait(incus.copy_volume_snapshot(scope, copier, POOL, name, "s1", copy),
                              120).outcome is Outcome.SUCCESS
            small = b"".join(incus.export_volume(scope, copier, POOL, copy))
            incus.delete_volume(scope, copier, POOL, copy)
            assert incus.wait(incus.delete_volume_snapshot(scope, current, POOL, name, "s1"),
                              60).outcome is Outcome.SUCCESS
            # The same archive with one large file before its end.
            entry = tarfile.TarInfo(f"{archive.VOLUME}/big")
            entry.size = BIG
            header, block = entry.tobuf(tarfile.USTAR_FORMAT), bytes(1 << 20)

            def chunks(small=small, header=header, block=block):
                yield small[:-1024]
                yield header
                for _ in range(BIG >> 20):
                    yield block
                yield bytes(1024)
            expected = archive.copy(chunks())

            def body(incoming, chunks=chunks, expected=expected):
                return lambda keys: rewrite.stream(chunks(), lambda text: rewrite.index(
                    text, name=incoming, keys=keys, size="1GiB", idmap=None), expected)

            assert incus.find_volume_import(scope, POOL, first) is None
            operation = incus.import_volume(scope, arriving, POOL, first, body(first))
            found = incus.find_volume_import(scope, POOL, first)
            other = incus.find_volume_import(scope, POOL, first + "x")
            elsewhere = [incus.find_volume_import(incus.scope("default", target=m), POOL, first)
                         for m in members if m != member]
            assert incus.wait(operation, 300).outcome is Outcome.SUCCESS
            assert found is not None and found.id == operation.id, late
            assert f"/1.0/storage-pools/{POOL}/volumes/custom/{first}" in {
                path.partition("?")[0] for path in found.resources["storage_volumes"]}
            assert other is None and elsewhere == [None] * (len(members) - 1)
            assert incus.find_volume_import(scope, POOL, first) is None
            incus.delete_volume(scope, arriving, POOL, first)

            operation = incus.import_volume(scope, arriving, POOL, second, body(second))
            running = incus.find_volume_import(scope, POOL, second)
            incus.delete_volume(scope, arriving, POOL, second)
            assert running is not None, late
            assert incus.wait(operation, 60).outcome is Outcome.SUCCESS
            assert incus.find_volume(scope, POOL, second) is None
            assert incus.find_volume_import(scope, POOL, second) is None
        finally:
            for volume, owner in ((copy, copier), (first, arriving), (second, arriving),
                                  (name, current)):
                if incus.find_volume(scope, POOL, volume) is not None:
                    incus.delete_volume(scope, owner, POOL, volume)


def test_a_network_and_its_rules_are_made_on_every_member_and_replaced(incus):
    """What a temporary copy of a stack runs on (ADR 0020, "As built: step 5"), under a name of
    its own: the real one may be in use."""
    scope, name, role = incus.scope("default"), "lab-iso0", "lab"
    members = sorted(m["server_name"] for m in incus.members())
    rule = {"action": "allow", "destination": "10.0.0.0/8", "state": "enabled"}
    try:
        incus.create_network(scope, name, role, description="corral's lab test",
                             config={"ipv4.address": "auto", "ipv6.address": "none"})
        made = incus.network(scope, name)
        assert sorted(made.data["locations"]) == members and made.data["status"] == "Created"
        assert "/" in made.config["ipv4.address"] and made.config[ROLE_KEY] == role
        incus.create_network(scope, name, role, description="", config={})      # it is there
        for egress in ([rule], [{**rule, "action": "drop"}, rule]):
            incus.put_network_acl(scope, name, role, egress=egress, ingress=[], description="d")
            held = incus.find_network_acl(scope, name)
            assert [r["action"] for r in held.data["egress"]] == [r["action"] for r in egress]
            assert held.config == {ROLE_KEY: role}
        incus.replace_network(scope, name, role, {"security.acls": name, "ipv4.nat": "false"})
        config = incus.network(scope, name).config
        assert (config["security.acls"], config["ipv4.nat"]) == (name, "false")
        assert config["ipv4.address"] == made.config["ipv4.address"]
        with pytest.raises(OwnershipError):
            incus.replace_network(scope, name, "other", {"ipv4.nat": "true"})
    finally:
        for path in (f"/1.0/networks/{name}", f"/1.0/network-acls/{name}"):
            try:
                incus._call("DELETE", path, scope=scope, timeout=60)
            except IncusError as error:
                print("left behind?", path, error)
    assert incus.find_network(scope, name) is None


@pytest.mark.parametrize("type_", ["container", "virtual-machine"])
def test_a_port_is_opened_from_inside_an_instance_on_every_member(incus, stack, type_):
    """LLMNR, which the Debian image's systemd-resolved listens on."""
    port = 5355
    for member in [m["server_name"] for m in incus.members()]:
        scope = incus.scope("default", target=member)
        owner, name = Owner(stack=stack, revision=1, service="probe"), _name("lab-port")
        network = next(n["name"] for n in incus.networks(incus.scope("default"))
                       if n.get("managed") and n.get("type") == "bridge"
                       and ROLE_KEY not in n["config"])
        operation = incus.create_instance(
            scope, owner, name, source=IMAGE, profiles=[], type_=type_,
            config={"limits.memory": "512MiB"}, devices={
                "root": {"type": "disk", "path": "/", "pool": POOL, "size": "4GiB"},
                "eth0": {"type": "nic", "name": "eth0", "network": network}})
        assert incus.wait(operation, timeout=300).outcome is Outcome.SUCCESS
        try:
            assert incus.wait(incus.change_instance_state(scope, owner, name, "start"),
                              timeout=60).outcome is Outcome.SUCCESS
            said, address = "", None
            for _ in range(60):
                address = next((a for a in global_addresses(incus.instance_state(scope, name))
                                if ":" not in a), None)
                try:
                    if address:
                        incus.port_forward(scope, owner, name, address, port).close()
                        said = "open"
                        break
                except IncusError as error:
                    said = str(error)
                time.sleep(1)
            assert said == "open", (member, address, said)
            incus.port_forward(scope, owner, name, "127.0.0.1", port).close()
            with pytest.raises(IncusError, match="refused"):
                incus.port_forward(scope, owner, name, address, 9)
            for other in ("10.44.0.11", "10.44.0.12"):
                with pytest.raises(ScopeError):
                    incus.port_forward(scope, owner, name, other, 8443)
            assert incus.running_on(scope, [name], []) == []
        finally:
            incus.wait(incus.change_instance_state(scope, owner, name, "stop", force=True), 60)
            incus.wait(incus.delete_instance(scope, owner, name), 60)
