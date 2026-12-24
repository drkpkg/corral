"""A backup is verified by starting its stack from it, in a copy that reaches nothing (ADR 0020,
"As built: step 5"): the simulated Incus and backups in memory. What each answer of the canary
means is test_isolation.py's, and what a copy keeps of the manifest is test_copying.py's."""

import dataclasses
import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy.exc import IntegrityError

from domains.backups import copies as records
from domains.backups import isolation, verify_actions
from domains.backups import verify as verifying
from domains.backups.models import Verification
from domains.operations import dispatcher, runner
from domains.operations.models import OperationStep
from domains.stacks import actions as stack_actions
from domains.stacks.models import StackSecret
from infrastructure.database import db
from infrastructure.incus.ownership import COPY_KEY, STACK_KEY
from shared.encryption import encrypt
from tests.domains.backups.conftest import ADMIN, DATA, OPERATOR, VERIFIED, VIEWER, GiB
from tests.infrastructure.incus.simulated import IMPORTING

pytestmark = pytest.mark.postgres
ACCEPT = {"accept_unknown_spool": True}
NETWORK = isolation.NAME
COPY, CANARY = isolation.RESERVED_PREFIXES
LONG = ("long",)


@pytest.fixture
def verify(api):
    def verify(backup, expect=202, body=ACCEPT):
        response = api.post(f"/api/v1/backups/{backup}/verify", json=body, headers=OPERATOR)
        assert response.status_code == expect, response.get_json()
        return response.get_json()
    return verify


@pytest.fixture
def record(api):
    def record(backup):
        listed = api.get("/api/v1/backups", headers=VIEWER).get_json()["backups"]
        return next(b for b in listed if b["id"] == backup)
    return record


@pytest.fixture
def ended(verified_shop, verify, follow):
    """Verify the shop's backup, and return both operations."""
    def ended():
        chain = follow(verify(verified_shop)["operation"])
        assert [o["kind"] for o in chain] == ["backup-verify", "verify-clear"]
        return chain
    return ended


@pytest.fixture
def once(monkeypatch):
    """A probe is tried once: what it says the first time decides."""
    monkeypatch.setattr(stack_actions, "PROBE_INTERVAL", 10_000)


def statuses(operations):
    return [o["status"] for o in operations]


def steps(operation):
    return [(s["action"], s["status"]) for s in operation["steps"]]


def broke(operation):
    """The first step that did not succeed: (its action, its status, what it said)."""
    return next(((s["action"], s["status"], s["detail"]) for s in operation["steps"]
                 if s["status"] != "succeeded"), None)


def started(sim):
    """The services of a copy that Incus was asked to start."""
    names = []
    for request in sim.sent("PUT"):
        name = request.url.path.split("/")[3]
        if request.url.path.endswith("/state") and name.startswith(COPY) \
                and json.loads(request.content)["action"] == "start":
            names.append(name)
    return names


def destroyed(sim):
    return [r.url.path for r in sim.sent("DELETE") if "exec-output" not in r.url.path]


# -- the whole way --------------------------------------------------------------------------------

def test_a_backup_that_starts_is_verified(verified_shop, record, copies, ended, sim):
    originals = {name: json.dumps(i, sort_keys=True) for (_, name), i in sim.instances.items()}
    for volume in sim.volumes.values():
        volume["data"] = b"written after the backup"
    seen = {}

    def look(said):
        for (_, name), instance in sim.instances.items():
            if COPY_KEY in instance["config"]:
                seen[name] = {**instance, "devices": dict(instance["devices"])}
        seen["volumes"] = [dict(v) for v in sim.volumes.values() if COPY_KEY in v["config"]]
        return said
    sim.canary = look
    chain = ended()
    assert statuses(chain) == ["completed", "completed"], (broke(chain[0]), broke(chain[1]))
    assert steps(chain[0]) == [(name, "succeeded") for name in (
        "read-description", "check-room", "import-copy-volume", "prepare-isolation",
        "check-room", "start-canary", "start-canary", "create-instance", "start-copy",
        "probe-ready", "create-instance", "write-files", "start-copy", "check-isolation")]
    found = record(verified_shop)
    assert found["status"] == "verified" and found["verified_at"] and found["readable_at"]
    assert (found["verify_error"], found["check_error"], found["verifying"]) == (None, None, False)

    # What there was of it, and that all of it is gone.
    services = {n: i for n, i in seen.items() if n.startswith(COPY)}
    assert len([n for n in seen if n.startswith(CANARY)]) == 2
    assert sorted(n.rpartition("-")[2] for n in services) == ["db", "web"]
    for name, instance in services.items():
        nic = instance["devices"]["eth0"]
        assert nic["network"] == NETWORK and nic["security.acls"] == NETWORK, name
        assert not nic.get("ipv4.address") and "host_name" not in nic
        assert instance["config"]["boot.autostart"] == "false"
        assert instance["config"]["cluster.evacuate"] == "stop" and instance["ephemeral"]
    (restored,) = seen["volumes"]
    assert restored["data"] == DATA                 # the backup's, not what the stack holds now
    assert copies() == []
    assert {n: json.dumps(i, sort_keys=True) for (_, n), i in sim.instances.items()} == originals
    assert [v["data"] for v in sim.volumes.values()] == [b"written after the backup"]
    # The network and its rules stay for the next one.
    assert sim.networks[NETWORK]["config"]["security.acls"] == NETWORK and NETWORK in sim.acls


def test_a_second_one_finds_the_network_there(verified_shop, ended, sim):
    ended()
    sim.networks[NETWORK]["config"].pop("security.acls")
    sim.networks[NETWORK]["config"]["ipv4.nat"] = "true"
    sim.acls[NETWORK]["egress"].reverse()
    assert statuses(ended()) == ["completed", "completed"]
    assert sim.networks[NETWORK]["config"]["ipv4.nat"] == "false"


def test_the_copy_is_listed_as_a_copy_and_nobody_acts_on_it(
        api, verified_shop, ended, sim, stacks_app):
    seen = {}

    def look(said):
        if not seen and any(n.startswith(COPY) for _, n in sim.instances):
            name = next(n for _, n in sim.instances if n.startswith(COPY))
            url = f"/api/v1/instances/default/{name}"
            seen["inventory"] = api.get("/api/v1/cluster/inventory", headers=VIEWER).get_json()
            seen["stacks"] = api.get("/api/v1/stacks", headers=VIEWER).get_json()["stacks"]
            seen["backups"] = api.get("/api/v1/stacks/shop/backups", headers=VIEWER).get_json()
            seen["one"] = api.get(url, headers=VIEWER)
            seen["acts"] = [
                api.post(f"{url}/state", json={"action": "stop"}, headers=OPERATOR),
                api.post(f"{url}/snapshots", json={"name": "s"}, headers=OPERATOR),
                api.get(f"{url}/files?path=/etc", headers=ADMIN),
                api.get(f"{url}/files/content?path=/etc/shadow", headers=ADMIN)]
            seen["writes"] = len(sim.sent("PUT")) + len(sim.sent("POST"))
        return said
    sim.canary = look
    ended()
    with stacks_app.app_context():
        (made,) = db.session.execute(db.select(Verification)).scalars()
    copied = {"id": made.stack_id, "name": "shop"}
    for kind in ("instances", "volumes"):
        listed = seen["inventory"][kind]
        ours = [o for o in listed if o["copy_of"]]
        assert ours and all(o["copy_of"] == copied and o["managed"] and o["stack"] == made.id
                            for o in ours)
        assert all(o["copy_of"] is None for o in listed if o["stack"] == made.stack_id)
    assert [s["name"] for s in seen["stacks"]] == ["shop"]
    assert seen["one"].status_code == 200 and seen["one"].get_json()["copy_of"] == copied
    assert {(r.status_code, r.get_json()["title"]) for r in seen["acts"]} == {
        (409, "Temporary copy")}
    shown = seen["backups"]["copy"]
    assert shown == {"id": made.id, "backup": verified_shop, "member": "node01",
                     "status": "running", "since": shown["since"], "error": None,
                     "operation": shown["operation"]}


# -- isolated, or not started ---------------------------------------------------------------------

@pytest.mark.parametrize("turn_, step, up", [
    (1, "start-canary", 0), (2, "start-copy", 0), (3, "start-copy", 1),
    (4, "check-isolation", 2)])
@pytest.mark.parametrize("lets, status", [
    ({"member": ("0", "open")}, "failed"), ({"control": ("1", "")}, "unknown")])
def test_no_service_starts_unless_the_canary_was_silent_just_before(
        verified_shop, record, copies, ended, sim, turn_, step, up, lets, status):
    """Asked before each start, and once more after the last probe."""
    asked = []

    def says(said):
        asked.append(1)
        return {**said, **lets} if len(asked) == turn_ else said
    sim.canary = says
    chain = ended()
    assert broke(chain[0])[:2] == (step, status) and statuses(chain) == [status, "completed"]
    assert len(started(sim)) == up and len(asked) == turn_
    assert copies() == []
    found = record(verified_shop)
    assert found["status"] == "readable" and found["verified_at"] is None
    assert found["verify_error"] == chain[0]["error"]


def cut_off(said):
    raise httpx.ReadError("cut on purpose")


@pytest.mark.parametrize("says, why", [
    (lambda said: {**said, "member": ("0", "open")}, "not isolated"),
    (lambda said: {**said, "control": ("1", "")}, "would prove nothing"),
    (cut_off, "the answer was lost"),
])
def test_what_runs_of_a_copy_is_stopped_once_it_may_not_be_shut_in(
        verified_shop, verify, follow, queued, sim, says, why):
    """Not by its removal, which is another operation and may wait for its turn."""
    asked = []

    def leaks(said):
        asked.append(1)
        return says(said) if len(asked) == 4 else said
    sim.canary = leaks
    operation = verify(verified_shop)["operation"]
    queued(1)
    chain = follow(operation)
    action, status, said = broke(chain[0])
    assert action == "check-isolation" and why in said and "is stopped" in said
    assert len(started(sim)) == 2 and chain[1]["status"] == "pending"
    assert not [n for _, n in sim.instances if n.startswith(COPY)]


def test_a_member_that_is_emptied_and_restored_starts_no_copy(ended, sim, copies, once):
    seen = []

    def empty(said):
        if not seen and sum(n.startswith(COPY) and i["status"] == "Running"
                            for (_, n), i in sim.instances.items()) == 2:
            seen.append("both ran")
            for action in ("evacuate", "restore"):
                sim(httpx.Request("POST", "https://192.0.2.10:8443/1.0/cluster/members/node01/"
                                  "state", json={"action": action}))
            seen.append(copies())
        return said
    sim.canary = empty
    ended()
    assert seen[0] == "both ran" and [n for n in seen[1] if "pgdata" not in n] == []


def test_a_copy_may_not_reach_the_stack_it_was_made_from(ended, sim):
    """The member's own firewall can hide it, and leave what is behind it open."""
    sim.canary = lambda said: {**said, "neighbour": ("1", "")}        # refused: it was reached
    original = next(i for (_, n), i in sim.instances.items() if n == "shop-db")
    action, status, why = broke(ended()[0])
    assert (action, status) == ("start-canary", "failed") and original["address"] in why
    # With none of its services running there is nothing of it to reach.
    for _, instance in sim.instances.items():
        instance["status"] = "Stopped"
    sim.canary = lambda said: said if "neighbour" not in said else pytest.fail("it was asked")
    assert ended()[0]["status"] == "completed"


def test_a_network_that_keeps_nothing_in_is_seen_from_inside(ended, sim, copies):
    """Incus shows its rules as they were written, and they do nothing."""
    sim.isolated = False
    chain = ended()
    action, status, why = broke(chain[0])
    assert (action, status) == ("start-canary", "failed") and "not isolated" in why
    assert started(sim) == [] and copies() == []


def test_a_network_of_that_name_that_is_not_corrals_is_left_alone(ended, sim):
    theirs = {"name": NETWORK, "type": "bridge", "managed": True,
              "config": {"ipv4.address": "10.9.9.1/24", "ipv4.nat": "true"}}
    sim.networks[NETWORK] = json.loads(json.dumps(theirs))
    chain = ended()
    assert broke(chain[0])[0] == "prepare-isolation" and chain[0]["status"] == "failed"
    assert sim.networks[NETWORK]["config"] == theirs["config"] and sim.acls == {}
    assert started(sim) == []


@pytest.mark.parametrize("key", ["security.acls", "ipv4.nat", "raw.dnsmasq", "egress", "ingress"])
def test_what_incus_did_not_keep_of_the_rules_stops_it(ended, sim, key):
    """The network was changed since the last copy, and Incus answers the write that corrects it
    without doing it."""
    ended()
    before = len(started(sim))
    network, acl = sim.networks[NETWORK]["config"], sim.acls[NETWORK]
    network.pop("security.acls")
    network.pop("raw.dnsmasq")
    network["ipv4.nat"] = "true"
    acl["egress"], acl["ingress"] = [], [*acl["ingress"], {"action": "allow", "state": "enabled"}]
    sim.ignore_network_key = key
    chain = ended()
    assert broke(chain[0])[:2] == ("prepare-isolation", "failed") and key.partition(".")[0] in (
        broke(chain[0])[2])
    assert len(started(sim)) == before


def test_what_else_uses_the_isolated_network_stops_it(ended, sim):
    ended()
    other = next(i for (_, n), i in sim.instances.items() if n == "shop-web")
    other["devices"]["eth1"] = {"type": "nic", "network": NETWORK}
    before = len(started(sim))
    chain = ended()
    action, status, why = broke(chain[0])
    assert (action, status) == ("prepare-isolation", "failed") and "shop-web" in why
    assert len(started(sim)) == before
    other["devices"].pop("eth1")
    sim.projects.add("web")
    sim.instances[("web", "guest")] = {**other, "devices": {
        "eth0": {"type": "nic", "network": NETWORK}}, "config": {}}
    assert "instance web/guest" in broke(ended()[0])[2]


def test_what_joins_the_isolated_network_later_stops_it_too(ended, sim):
    asked = []

    def join(said):
        asked.append(1)
        if len(asked) == 3:
            other = next(i for (_, n), i in sim.instances.items() if n == "shop-web")
            other["devices"]["eth1"] = {"type": "nic", "network": NETWORK}
        return said
    sim.canary = join
    action, status, why = broke(ended()[0])
    assert (action, status) == ("check-isolation", "failed") and "shop-web" in why


def test_the_stacks_network_is_not_shared(ended, sim):
    sim.next_subnet = "10.42.0.129/25"              # inside incusbr0's 10.42.0.0/24
    action, status, why = broke(ended()[0])
    assert (action, status) == ("prepare-isolation", "failed") and "overlaps" in why
    assert started(sim) == []


@pytest.mark.parametrize("change, why", [
    (lambda sim: sim.network_of.update({
        (NETWORK, "node01"): {"bridge.external_interfaces": "eth1"}}),
     "bridge.external_interfaces, which corral did not set"),
    (lambda sim: sim.networks[NETWORK].update(status="Errored"), "is Errored"),
    (lambda sim: sim.networks[NETWORK].update(locations=["node02"]), "is not on node01"),
])
def test_a_network_that_is_not_ready_on_the_member_stops_it(ended, sim, change, why):
    ended()
    before = len(started(sim))
    change(sim)
    action, status, said = broke(ended()[0])
    assert (action, status) == ("prepare-isolation", "failed") and why in said
    assert len(started(sim)) == before


def test_a_second_canary_without_an_address_proves_nothing(ended, sim, monkeypatch):
    monkeypatch.setattr(verify_actions, "ADDRESS_WAIT", 0)
    find = stack_actions.address_of
    monkeypatch.setattr(stack_actions, "address_of", lambda incus, scope, name: (
        None if name.startswith(CANARY) else find(incus, scope, name)))
    action, status, why = broke(ended()[0])
    assert (action, status) == ("start-canary", "unknown") and "got no address" in why
    assert started(sim) == []


@pytest.mark.parametrize("tamper, why", [
    (lambda i: i["devices"].update({"lan": {"type": "nic", "network": "incusbr0"}}), "lan"),
    (lambda i: i["devices"].update({"eth0": {"type": "nic", "network": "incusbr0"}}), "eth0"),
    (lambda i: i["config"].update({"raw.lxc": "lxc.net.1.type = phys"}), "raw.lxc"),
    (lambda i: i.update(profiles=["default"]), "profile"),
    (lambda i: i["devices"]["vol-pgdata"].update(source="shop-pgdata"), "vol-pgdata"),
])
def test_an_instance_that_is_not_as_it_was_made_is_not_started(ended, sim, tamper, why):
    """Something changed it after it was created and before it starts."""
    def says(said):
        for (_, name), instance in sim.instances.items():
            if name.startswith(COPY) and name.endswith("-db"):
                tamper(instance)
        return said
    sim.canary = says
    make = verify_actions.ACTIONS["create-instance"]

    def created(ctx):
        result = make.run(ctx)
        says({})
        return result
    with pytest.MonkeyPatch.context() as patched:
        patched.setitem(verify_actions.ACTIONS, "create-instance",
                        dataclasses.replace(make, run=created))
        chain = ended()
    action, status, said = broke(chain[0])
    assert (action, status) == ("start-copy", "failed") and why in said and started(sim) == []
    assert chain[1]["status"] == "completed"


def test_the_copys_volumes_are_the_copys(ended, sim, monkeypatch):
    """The device names a volume that has another owner by the time it starts."""
    make = verify_actions.ACTIONS["create-instance"]

    def created(ctx):
        result = make.run(ctx)
        for volume in sim.volumes.values():
            if COPY_KEY in volume["config"]:
                volume["config"][STACK_KEY] = "somebody"
        return result
    monkeypatch.setitem(verify_actions.ACTIONS, "create-instance",
                        dataclasses.replace(make, run=created))
    action, status, said = broke(ended()[0])
    assert (action, status) == ("start-copy", "failed") and "is not the copy's" in said
    assert started(sim) == []


def test_a_copy_with_one_service_needs_one_canary(api, target, put, plan, apply, sim, memory,
                                                 take, verify, follow, monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    target()
    one = VERIFIED[:VERIFIED.index("    web:")] + VERIFIED[VERIFIED.index("  backups:"):]
    assert put(one).status_code == 201
    assert apply(plan()["id"])["status"] == "completed"
    for volume in sim.volumes.values():
        volume["data"] = DATA
    chain = follow(verify(take()["id"])["operation"])
    assert [s["action"] for s in chain[0]["steps"]].count("start-canary") == 1
    assert statuses(chain) == ["completed", "completed"], broke(chain[0])


# -- what each end says of the backup -------------------------------------------------------------

BEFORE = "2026-01-01T00:00:00+00:00"


@pytest.fixture
def at(change, verified_shop):
    """The backup at a level, reached some time ago, with an error from the last look."""
    from datetime import datetime
    then = datetime.fromisoformat(BEFORE)

    def at(level):
        change(verified_shop, status=level, check_error="old", verify_error="old",
               readable_at=then if level != "stored" else None,
               verified_at=then if level == "verified" else None)
    return at


def damaged(sim, memory):
    memory.spoil = lambda content: content[:-2000] + bytes(1000) + content[-1000:]


def not_ready(sim, memory):
    sim.exec_rules = lambda name, command: (1, "no") if name.startswith(COPY) else None


def leaks(sim, memory):
    sim.isolated = False


def silent_target(sim, memory):
    memory.down = True


def odd_form(sim, memory):
    """Something other than Incus wrote it: corral cannot name its volume anew."""
    memory.spoil = lambda content: bytes(512) + content


def cut(sim, memory):
    memory.cut = True                       # it stops answering in the middle of the volume


OLD, NEW = "old", "new"


@pytest.mark.parametrize("before", ["stored", "readable", "verified"])
@pytest.mark.parametrize("how, ends, level, readable_at, verified_at, errors", [
    (lambda sim, memory: None, "completed", "verified", NEW, NEW, (None, None)),
    (damaged, "failed", "stored", None, None, ("told", None)),
    (not_ready, "failed", "readable", NEW, None, (None, "told")),
    (leaks, "failed", None, NEW, OLD, (None, "told")),
    (silent_target, "unknown", "same", OLD, OLD, ("old", "told")),
    (cut, "failed", "same", OLD, OLD, ("old", "told")),
    (odd_form, "failed", "same", OLD, OLD, ("old", "told")),
])
def test_a_level_goes_down_only_for_what_was_seen_of_the_backup(
        verified_shop, at, record, ended, sim, memory, once, before, how, ends, level,
        readable_at, verified_at, errors):
    at(before)
    how(sim, memory)
    chain = ended()
    assert chain[0]["status"] == ends, broke(chain[0])
    found = record(verified_shop)
    kept = {"stored": None, "readable": BEFORE, "verified": BEFORE}[before]

    def when(value, expected, old):
        return {NEW: value not in (None, BEFORE), OLD: value == old, None: value is None}[expected]
    # A copy that was made whole and could not be tried: the data was read back all the same.
    expected = {None: "verified" if before == "verified" else "readable", "same": before}.get(
        level, level)
    assert found["status"] == expected
    assert when(found["readable_at"], readable_at, kept), found
    assert when(found["verified_at"], verified_at, kept if before == "verified" else None), found
    for error, said in zip(errors, (found["check_error"], found["verify_error"]), strict=True):
        assert (said == chain[0]["error"]) if error == "told" else (said == error)


def probing(sim, answer):
    """What Incus answers to each try of a copy's probe: `answer(nth, the instance's name)`, or
    None for what it always does."""
    run, tries = sim._exec, []

    def _exec(request, name):
        if name.startswith(COPY):
            tries.append(name)
            said = answer(len(tries), name)
            if said is not None:
                return said
        return run(request, name)
    sim._exec = _exec
    return tries


def busy(message="try again later"):
    return httpx.Response(500, json={"type": "error", "error_code": 500, "error": message})


def test_an_incus_that_fails_for_a_moment_is_asked_again(verified_shop, record, ended, sim):
    tries = probing(sim, lambda nth, name: busy() if nth < 3 else None)
    assert ended()[0]["status"] == "completed" and len(tries) == 3
    assert record(verified_shop)["status"] == "verified"


def test_what_incus_could_not_do_is_not_said_of_the_backup(verified_shop, at, record, ended, sim,
                                                          once):
    at("verified")
    probing(sim, lambda nth, name: busy())
    chain = ended()
    assert broke(chain[0])[:2] == ("probe-ready", "unknown")
    found = record(verified_shop)
    assert found["status"] == "verified" and "try again later" in found["verify_error"]


def test_a_service_that_stopped_is_not_ready(verified_shop, at, record, ended, sim, once):
    """Incus deleted it as it stopped, and has nothing to ask."""
    at("verified")

    def crash(nth, name):
        sim._stop(("default", name))
    probing(sim, crash)
    chain = ended()
    action, status, why = broke(chain[0])
    assert (action, status) == ("probe-ready", "failed") and "its instance is gone" in why
    assert statuses(chain)[1] == "completed" and record(verified_shop)["status"] == "readable"


def test_a_member_that_is_being_emptied_says_nothing_of_the_backup(
        verified_shop, at, record, ended, sim, once):
    at("verified")

    def leaves(nth, name):
        sim.members[0]["status"] = "Evacuated"
        sim._stop(("default", name))
    probing(sim, leaves)
    chain = ended()
    assert broke(chain[0])[1] == "unknown" and "node01 is Evacuated" in broke(chain[0])[2]
    assert record(verified_shop)["status"] == "verified"


@pytest.mark.parametrize("before, ends, level", [
    ("verified", None, "verified"), ("readable", None, "readable"), ("stored", None, "readable"),
    ("verified", "failed", "stored"), ("verified", "unknown", "verified")])
def test_reading_a_backup_back_keeps_what_starting_it_showed(
        api, verified_shop, at, record, memory, before, ends, level):
    at(before)
    if ends == "failed":
        damaged(None, memory)
    memory.down = ends == "unknown"
    assert api.post(f"/api/v1/backups/{verified_shop}/check", headers=OPERATOR).status_code == 202
    found = record(verified_shop)
    assert found["status"] == level
    assert (found["verified_at"] is not None) is (level == "verified")


# -- what stops one from beginning ----------------------------------------------------------------

def huge(sim):
    sim.pools["corral"]["space"]["used"] = 198 * GiB


def pool_unknown(sim):
    sim.pools["corral"]["space"] = {"total": None, "used": None}


def no_memory(sim):
    sim.memory = {"total": 2 * GiB, "used": 2 * GiB - 2**20}


def memory_unknown(sim):
    sim.memory = {"total": 2 * GiB}


def offline(sim):
    sim.members[0]["status"] = "Offline"


def no_address(sim):
    sim.networks["incusbr0"]["config"]["ipv4.address"] = "none"


def lacking(sim):
    sim.extensions = [e for e in sim.extensions if e != "network_acl"]


def no_port(sim):
    sim.members[0]["url"] = "https://192.0.2.10"


@pytest.mark.parametrize("how, why", [
    (huge, "corral"), (pool_unknown, "unknown"), (no_memory, "MiB of memory free"),
    (memory_unknown, "the free memory of node01 is unknown"), (offline, "is Offline"),
    (no_address, "has no IPv4 address"), (lacking, "Incus lacks network_acl"),
    (no_port, "the address of node01 is unknown"),
])
def test_what_is_missing_or_unknown_stops_it_before_anything_is_made(
        verified_shop, verify, sim, copies, how, why):
    how(sim)
    before = len(sim.sent("POST"))
    answer = verify(verified_shop, 409)
    assert answer["title"] == "Cannot be verified now" and answer["spool"] is None
    assert any(why in problem for problem in answer["problems"]), answer["problems"]
    assert len(sim.sent("POST")) == before and copies() == []


@pytest.mark.parametrize("name", [f"{COPY}0a0a0a0a-db", f"{CANARY}0a0a0a0a-b"])
def test_a_name_that_somebody_has_is_not_taken(verified_shop, verify, sim, monkeypatch, name):
    monkeypatch.setattr(records, "new_id", lambda: "0a0a0a0a-0000-4000-8000-000000000000")
    sim.add_unmanaged(name)
    (problem,) = verify(verified_shop, 409)["problems"]
    assert name in problem and "belongs to nobody" in problem


@pytest.mark.parametrize("during, how, level", [
    ("read-description", huge, "stored"), ("import-copy-volume", no_memory, "readable")])
def test_room_that_was_taken_meanwhile_stops_it(verified_shop, at, record, ended, sim, copies,
                                                monkeypatch, during, how, level):
    """The queue and the import may take hours."""
    at("stored")
    action = verify_actions.ACTIONS[during]

    def run(ctx):
        how(sim)
        return action.run(ctx)
    monkeypatch.setitem(verify_actions.ACTIONS, during, dataclasses.replace(action, run=run))
    chain = ended()
    assert broke(chain[0])[:2] == ("check-room", "failed") and started(sim) == []
    assert record(verified_shop)["status"] == level and copies() == []


def test_a_project_with_networks_of_its_own_cannot_have_a_copy(
        api, target, put, plan, apply, sim, memory, moment, take, verify, monkeypatch):
    """The isolated network is the default project's, and that one always has its own."""
    monkeypatch.setenv("TZ", "UTC")
    sim.projects.add("web")
    target()
    assert put(VERIFIED.replace("project: default", "project: web")).status_code == 201
    apply(plan()["id"])
    for volume in sim.volumes.values():
        volume["data"] = DATA
    backup = take()["id"]
    sim.project_config["web"] = {"features.networks": "true"}
    (problem,) = verify(backup, 409)["problems"]
    assert "project web keeps networks of its own" in problem
    sim.project_config["web"] = {"features.networks": "false"}
    verify(backup)


def test_the_room_for_the_archive_is_asked_for_when_it_is_unknown(verified_shop, verify, sim):
    answer = verify(verified_shop, 409, {})
    assert answer["spool"]["free"] is None and answer["spool"]["member"] == "node01"
    assert len(answer["problems"]) == 1
    # Accepting is of no use while something else is in the way.
    no_memory(sim)
    assert verify(verified_shop, 409, {})["spool"] is None
    assert len(verify(verified_shop, 409)["problems"]) == 1


def test_a_second_copy_of_a_stack_waits_for_the_first_to_be_gone(
        api, verified_shop, verify, ended, sim, copies, stacks_app, turn, moment):
    sim.hold.add("Stopping instance")
    chain = ended()
    assert statuses(chain) == ["completed", "unknown"] and copies() != []
    answer = verify(verified_shop, 409)
    assert "is still on node01" in answer["problems"][0] and len(answer["problems"]) == 1
    shown = api.get("/api/v1/stacks/shop/backups", headers=VIEWER).get_json()["copy"]
    assert shown["status"] == "left" and shown["error"] == chain[1]["error"]
    sim.hold.clear()
    for held in sim.operations.values():
        held["status"] = "Success"
    with stacks_app.app_context():
        ended_at = records.last_operation(db.session.execute(
            db.select(Verification)).scalar_one()).finished_at
        for wait, opened in ((9, 0), (10, 1), (30, 0)):
            assert len(verifying.clear_left(ended_at + timedelta(minutes=wait), "clock")) == opened
    assert copies() == []
    verify(verified_shop)


@pytest.fixture
def second_shop(put, plan, apply, sim, verified_shop, take, api):
    """Another stack whose backups are verified, on the same member. Returns the id of one."""
    assert put(VERIFIED.replace("name: shop", "name: store"), "store").status_code == 201
    assert apply(plan("store")["id"])["status"] == "completed"
    for (_, _, name), volume in sim.volumes.items():
        if name.startswith("store"):
            volume["data"] = DATA
    response = api.post("/api/v1/stacks/store/backups", json={"target": "nas"}, headers=OPERATOR)
    assert response.status_code == 202
    return response.get_json()["id"]


def test_two_stacks_are_verified_one_after_the_other(verified_shop, second_shop, verify, record,
                                                     queued, copies):
    """The first copy is removed before the second is made: both need the one isolated network."""
    first, second = (verify(b)["operation"] for b in (verified_shop, second_shop))
    clearing = second + 1
    assert queued() == [first, clearing, second, clearing + 1]
    assert [record(b)["status"] for b in (verified_shop, second_shop)] == ["verified"] * 2
    assert copies() == []


def test_a_removal_that_was_cut_goes_before_the_next_copy(
        verified_shop, second_shop, verify, record, queued, copies, stacks_app, monkeypatch):
    """The worker died in the middle of it. The next one finds the other copy's job first, and the
    dead one still holds the removal."""
    first, second = (verify(b)["operation"] for b in (verified_shop, second_shop))
    remove = verify_actions.ACTIONS["remove-copy"]

    def dies(ctx):
        raise _Died
    monkeypatch.setitem(verify_actions.ACTIONS, "remove-copy",
                        dataclasses.replace(remove, run=dies))
    with pytest.raises(_Died):
        queued()
    monkeypatch.setitem(verify_actions.ACTIONS, "remove-copy", remove)
    held, waited = [True, True, False], []
    monkeypatch.setattr(runner, "being_run", lambda operation_id: held.pop(0) if held else False)
    monkeypatch.setattr(verifying.time, "sleep", waited.append)
    ran = queued()
    clearing = second + 1
    assert ran == [second, clearing, second, clearing + 1] and len(waited) == 2
    assert [record(b)["status"] for b in (verified_shop, second_shop)] == ["verified"] * 2
    assert copies() == []


def test_a_copy_of_another_stack_that_could_not_be_removed_stops_it(
        verified_shop, second_shop, verify, ended, sim):
    sim.hold.add("Stopping instance")
    ended()
    (problem,) = verify(second_shop, 409)["problems"]
    assert "of shop" in problem and "is still on node01" in problem


def test_the_database_holds_one_copy_for_each_stack(verified_shop, ended, stacks_app):
    ended()
    with stacks_app.app_context():
        first = db.session.execute(db.select(Verification)).scalar_one()

        def another():
            db.session.add(Verification(
                id=records.new_id(), stack_id=first.stack_id, backup_id=first.backup_id,
                revision=1, created_by="t", volumes=[], project="default", member="node01"))
            db.session.flush()
        another()                                   # the first one is gone
        with pytest.raises(IntegrityError, match="backup_verification_one_copy"):
            another()
        db.session.rollback()


@pytest.mark.parametrize("status", ["running", "deleting", "failed"])
def test_only_a_complete_backup_is_verified(verified_shop, verify, change, sim, status):
    change(verified_shop, status=status, completed_at=None)
    before = len(sim.requests)
    assert verify(verified_shop, 409)["title"] == "Not a complete backup"
    assert len(sim.requests) == before


def test_verify_answers_for_what_is_not_there_and_for_who_may_not(api, verify, verified_shop):
    assert verify("b-0", 404)["title"] == "No such backup"
    assert api.post(f"/api/v1/backups/{verified_shop}/verify", json={},
                    headers=VIEWER).status_code == 403


# -- removing it, whatever happened ---------------------------------------------------------------

class _Died(BaseException):
    """The worker's process is gone: nothing more is written."""


STEPS = 14


@pytest.mark.parametrize("nth", range(1, STEPS + 3))
def test_a_worker_that_dies_after_any_step_leaves_nothing_behind(
        api, verified_shop, record, copies, ended, sim, stacks_app, monkeypatch, nth):
    """The step did its work and nobody wrote that down. The next worker goes on from there."""
    ran = []

    def dying(action):
        def run(ctx):
            result = action.run(ctx)
            ran.append(action.name)
            if len(ran) == nth:
                raise _Died
            return result
        return dataclasses.replace(action, run=run)
    for name, action in list(verify_actions.ACTIONS.items()):
        monkeypatch.setitem(verify_actions.ACTIONS, name, dying(action))
    with pytest.raises(_Died):
        ended()
    with stacks_app.app_context():
        assert len(runner.resume_abandoned(LONG)) == 1
    assert copies() == [] and record(verified_shop)["status"] == "verified"
    shown = api.get("/api/v1/stacks/shop/backups", headers=VIEWER).get_json()
    assert shown["copy"] is None


def test_a_verification_that_goes_on_reads_the_description_again_first(
        verified_shop, verify, follow, sim, memory, stacks_app, copies, monkeypatch, at):
    """Its secrets are not known otherwise, and nothing could hide them in an error."""
    at("verified")
    action = verify_actions.ACTIONS["import-copy-volume"]

    def dies(ctx):
        raise _Died
    monkeypatch.setitem(verify_actions.ACTIONS, action.name, dataclasses.replace(action, run=dies))
    with pytest.raises(_Died):
        verify(verified_shop)
    monkeypatch.setitem(verify_actions.ACTIONS, action.name, action)
    memory.down = True
    with stacks_app.app_context():
        (operation,) = runner.resume_abandoned(LONG)
    chain = follow(operation)
    assert broke(chain[0])[:2] == ("read-description", "unknown")
    assert statuses(chain) == ["unknown", "completed"] and copies() == []


def test_a_probe_that_hangs_does_not_keep_the_copy(ended, sim, copies, once):
    """It asks a network that answers nothing. Incus cannot cancel a command, which ends with its
    instance."""
    def hangs(nth, name):
        sim.hold.add("Executing command")
    probing(sim, hangs)
    chain = ended()
    assert broke(chain[0])[:2] == ("probe-ready", "unknown")
    assert chain[1]["status"] == "completed" and copies() == []


def test_a_copy_whose_member_is_gone_is_over(ended, sim, copies, stacks_app):
    """It was taken out of the cluster by force, with what Incus was doing there."""
    sim.hold.add(IMPORTING)
    assert statuses(ended()) == ["unknown", "unknown"] and copies() != []
    sim.members[0]["server_name"] = "node02"
    for key in [k for k, v in sim.volumes.items() if COPY_KEY in v["config"]]:
        del sim.volumes[key]
    with stacks_app.app_context():
        found = db.session.execute(db.select(Verification)).scalar_one()
        assert verifying.clear_left(records.last_operation(found).finished_at + records.AGAIN, "c")
    with stacks_app.app_context():
        assert db.session.execute(db.select(Verification)).scalar_one().removed_at is not None


@pytest.mark.parametrize("operation", [IMPORTING, "Creating instance", "Starting instance"])
@pytest.mark.parametrize("fate", ["hold", "vanish", "unnamed"])
def test_nothing_is_removed_under_incus(verified_shop, copies, ended, sim, stacks_app, operation,
                                        fate, monkeypatch):
    """An operation that Incus still runs, or that is gone and nobody saw end. `unnamed`: Incus
    does not say what the one it runs is on, and only corral's record of it tells."""
    alive = {n for _, n in sim.instances}
    if fate == "unnamed":
        begin = sim._operation
        monkeypatch.setattr(sim, "_operation", lambda what, resources=None, *rest, **more: begin(
            what, None if what == operation else resources, *rest, **more))
    getattr(sim, "hold" if fate == "unnamed" else fate).add(operation)
    chain = ended()
    if fate == "vanish":
        # What it left tells how it ended, and the copy is removed in any case.
        assert chain[1]["status"] == "completed" and copies() == []
        return
    assert statuses(chain) == ["unknown", "unknown"]
    assert "nothing is deleted under it" in chain[1]["error"] and copies() != []
    assert not [p for p in destroyed(sim) if COPY in p or "canary" in p]
    for held in sim.operations.values():
        held["status"] = "Success"
    sim.hold.clear()
    with stacks_app.app_context():
        found = db.session.execute(db.select(Verification)).scalar_one()
        later = records.last_operation(found).finished_at + records.AGAIN
        assert verifying.clear_left(later, "clock")
    assert copies() == [] and {n for _, n in sim.instances} == alive


@pytest.mark.parametrize("fate", ["hold", "vanish", "lose"])
def test_a_removal_that_was_not_seen_to_end_is_tried_again(copies, ended, sim, stacks_app, fate):
    if fate == "lose":
        sim.lose_answer["delete"] = 1
    else:
        getattr(sim, fate).add("Stopping instance")
    chain = ended()
    assert chain[0]["status"] == "completed"
    if chain[1]["status"] != "completed":
        assert chain[1]["status"] == "unknown"
        sim.hold.clear()
        for held in sim.operations.values():
            held["status"] = "Success"
        with stacks_app.app_context():
            found = db.session.execute(db.select(Verification)).scalar_one()
            assert found.removed_at is None
            verifying.clear_left(records.last_operation(found).finished_at + records.AGAIN, "c")
    assert copies() == []
    with stacks_app.app_context():
        assert db.session.execute(db.select(Verification)).scalar_one().removed_at is not None


def test_the_removal_waits_for_an_import_nobody_recorded(ended, sim, copies, monkeypatch,
                                                        stacks_app):
    """The worker died between Incus's answer and the record of its operation."""
    sim.hold.add(IMPORTING)

    def dies(self, operation, timeout=None):
        raise _Died
    with monkeypatch.context() as patched:
        patched.setattr(dispatcher.StepContext, "wait", dies)
        with pytest.raises(_Died):
            ended()
    # The clearing is run by itself, as after a step that ended without knowing of it.
    with stacks_app.app_context():
        found = db.session.execute(db.select(Verification)).scalar_one()
        operation = records.last_operation(found)
        assert db.session.execute(db.select(OperationStep.incus_operation).filter_by(
            operation_id=operation.id, action="import-copy-volume")).scalar_one() is None
        operation.status = "unknown"
        db.session.commit()
        runner.queue(clearing := verifying._open_clear(found, "t"))
        db.session.commit()
        clearing = clearing.id
        runner.queue(db.session.get(type(operation), clearing))
        assert db.session.get(type(operation), clearing).status == "unknown"
    assert not [p for p in destroyed(sim) if COPY in p]


# -- secrets --------------------------------------------------------------------------------------

def test_a_secret_of_the_backup_is_hidden_wherever_incus_says_it(
        verified_shop, ended, sim, record, stacks_app):
    """The copy gets the password that the backup holds. The stack has another one by now."""
    instance = next(i for (_, n), i in sim.instances.items() if n == "shop-db")
    old = instance["config"]["environment.POSTGRES_PASSWORD"]
    with stacks_app.app_context():
        row = db.session.execute(db.select(StackSecret)).scalar_one()
        row.value_encrypted, row.replaced_encrypted = encrypt("a-new-password"), None
        db.session.commit()

    class Refuses(dict):
        def get(self, name, default=None):
            return f"Invalid environment: {old}" if name.startswith(COPY) else default
    sim.fail_create = Refuses()
    chain = ended()
    created = [json.loads(r.content)["config"] for r in sim.sent("POST")
               if r.url.path == "/1.0/instances" and COPY in r.content.decode()]
    assert [c["environment.POSTGRES_PASSWORD"] for c in created] == [old]
    said = json.dumps([chain, record(verified_shop)])
    assert "Invalid environment" in said and old not in said
