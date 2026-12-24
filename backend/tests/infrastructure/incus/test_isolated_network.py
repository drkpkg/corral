"""What a temporary copy asks of the client (ADR 0020, "As built: step 5"): a network and an ACL
that corral makes for itself, a port of an instance opened by Incus, what Incus is doing to some
objects, and the key that tells a copy from the stack it was made from."""

import json

import httpcore
import httpx
import pytest

from infrastructure.incus import (
    IncusClient,
    IncusError,
    Owner,
    OwnershipError,
    PreconditionFailed,
    ScopeError,
)
from infrastructure.incus.ownership import COPY_KEY, ROLE_KEY, STACK_KEY, check_owner
from tests.infrastructure.incus.simulated import SimulatedIncus

STACK, COPY = "11111111-1111-4111-8111-111111111111", "cccccccc-3333-4333-8333-333333333333"
OURS, COPIED = Owner(STACK, 3), Owner(COPY, 3, copy_of=STACK)
NET, ROLE = "corral-verify", "isolation"
RULE = {"action": "allow", "destination": "10.9.0.0/24", "state": "enabled"}


@pytest.fixture
def sim():
    sim = SimulatedIncus()
    sim.members.append({**sim.members[0], "server_name": "node02",
                        "url": "https://192.0.2.11:8443"})
    return sim


@pytest.fixture
def incus(sim):
    return IncusClient(["https://192.0.2.10:8443"], client_cert="", client_key="",
                       server_cert="", transport=httpx.MockTransport(sim))


@pytest.fixture
def scope(incus):
    return incus.scope("default")


def create(incus, scope, **config):
    incus.create_network(scope, NET, ROLE, config={"ipv4.address": "auto", **config},
                         description="d")


def posts(sim, path="/1.0/networks"):
    return [(r.url.params.get("target"), json.loads(r.content)) for r in sim.sent("POST")
            if r.url.path == path]


# -- the network ----------------------------------------------------------------------------------

def test_a_network_is_defined_on_every_member_and_then_made(incus, scope, sim):
    create(incus, scope, **{"ipv4.nat": "false"})
    assert [target for target, _ in posts(sim)] == ["node01", "node02", None]
    assert all("config" not in body for target, body in posts(sim) if target)
    made = incus.network(scope, NET)
    assert made.config[ROLE_KEY] == ROLE and made.config["ipv4.nat"] == "false"
    assert made.data["locations"] == ["node01", "node02"] and made.data["status"] == "Created"
    before = len(posts(sim))
    create(incus, scope)                            # it is there
    assert len(posts(sim)) == before


def test_a_network_that_was_cut_while_it_was_defined_is_finished(incus, scope, sim):
    sim(httpx.Request("POST", "https://192.0.2.10:8443/1.0/networks?project=default&target=node01",
                      json={"name": NET, "type": "bridge"}))
    assert incus.network(scope, NET).data["status"] == "Pending"
    before = len(posts(sim))
    create(incus, scope)
    assert [target for target, _ in posts(sim)[before:]] == ["node02", None]
    assert incus.network(scope, NET).data["status"] == "Created"


def test_a_network_somebody_else_made_is_not_written(incus, scope, sim):
    for config in ({}, {ROLE_KEY: "other"}, {ROLE_KEY: ROLE, STACK_KEY: STACK}):
        sim.networks[NET] = {"name": NET, "type": "bridge", "managed": True, "config": config}
        writes = len(sim.sent("POST")) + len(sim.sent("PUT"))
        with pytest.raises(OwnershipError):
            create(incus, scope)
        with pytest.raises(OwnershipError):
            incus.replace_network(scope, NET, ROLE, {"ipv4.nat": "false"})
        assert len(sim.sent("POST")) + len(sim.sent("PUT")) == writes


def test_a_network_is_replaced_only_as_it_was_read(incus, scope, sim):
    create(incus, scope, **{"ipv4.nat": "true", "ipv6.address": "none"})
    incus.replace_network(scope, NET, ROLE, {"ipv4.nat": "false"}, unset=["ipv6.address"])
    config = incus.network(scope, NET).config
    assert config["ipv4.nat"] == "false" and "ipv6.address" not in config
    assert config[ROLE_KEY] == ROLE and config["ipv4.address"] != "auto"

    read = sim._network

    def changed_behind(request, name):
        answer = read(request, name)
        sim.networks[name]["version"] = sim.networks[name].get("version", 1) + 1
        return answer
    sim._network = changed_behind
    with pytest.raises(PreconditionFailed):
        IncusClient(["https://192.0.2.10:8443"], client_cert="", client_key="", server_cert="",
                    transport=httpx.MockTransport(lambda r: changed_behind(r, NET)
                                                  if r.method == "GET" and r.url.path.endswith(NET)
                                                  else sim(r))
                    ).replace_network(scope, NET, ROLE, {"ipv4.nat": "true"})
    assert sim.networks[NET]["config"]["ipv4.nat"] == "false"


@pytest.mark.parametrize("key", [ROLE_KEY, STACK_KEY])
def test_corrals_keys_are_never_the_callers(incus, scope, key):
    with pytest.raises((OwnershipError, ValueError, ScopeError)):
        create(incus, scope, **{key: "x"})
    create(incus, scope)
    with pytest.raises((OwnershipError, ValueError, ScopeError)):
        incus.replace_network(scope, NET, ROLE, {key: "x"})


def test_an_acl_is_always_written_whole(incus, scope, sim):
    """A PATCH that has rules and no `config` ends the connection (Incus 7.8)."""
    assert incus.find_network_acl(scope, NET) is None
    for egress in ([RULE], [RULE, {**RULE, "action": "drop"}]):
        incus.put_network_acl(scope, NET, ROLE, egress=egress, ingress=[], description="d")
        held = incus.find_network_acl(scope, NET)
        assert held.data["egress"] == egress and held.config == {ROLE_KEY: ROLE}
    assert not sim.sent("PATCH")
    sim.acls[NET]["config"] = {}
    with pytest.raises(OwnershipError):
        incus.put_network_acl(scope, NET, ROLE, egress=[], ingress=[], description="d")
    assert len(sim.acls[NET]["egress"]) == 2


# -- whose it is ----------------------------------------------------------------------------------

@pytest.mark.parametrize("config, owner, ok", [
    ({STACK_KEY: STACK}, OURS, True), ({STACK_KEY: COPY, COPY_KEY: STACK}, COPIED, True),
    ({STACK_KEY: COPY, COPY_KEY: STACK}, Owner(COPY, 3), False),
    ({STACK_KEY: COPY}, COPIED, False), ({STACK_KEY: STACK}, COPIED, False),
    ({STACK_KEY: COPY, COPY_KEY: STACK}, OURS, False),
    ({STACK_KEY: COPY, COPY_KEY: COPY}, COPIED, False)])
def test_a_copy_is_reached_only_by_an_owner_that_names_its_stack(config, owner, ok):
    if ok:
        check_owner("instance", "i", config, owner)
        return
    with pytest.raises(OwnershipError):
        check_owner("instance", "i", config, owner)


def test_what_is_made_for_a_copy_carries_both_keys():
    assert COPIED.keys()[STACK_KEY] == COPY and COPIED.keys()[COPY_KEY] == STACK
    assert COPY_KEY not in OURS.keys()


# -- a port ---------------------------------------------------------------------------------------

@pytest.fixture
def box(incus, sim):
    scope = incus.scope("default", target="node01")
    incus.wait(incus.create_instance(scope, COPIED, "box", source={
        "type": "image", "alias": "debian/13"}, profiles=[]), 5)
    incus.wait(incus.change_instance_state(scope, COPIED, "box", "start", timeout=5), 5)
    state = incus.instance_state(scope, "box")
    return scope, next(a["address"] for a in state["network"]["eth0"]["addresses"]
                       if a["scope"] == "global" and a["family"] == "inet")


def test_a_port_is_opened_from_inside_the_instance(incus, sim, box):
    scope, address = box
    sim.ports = lambda name, to, port: b"hello"
    for to in (address, "127.0.0.1"):
        with incus.port_forward(scope, COPIED, "box", to, 80) as stream:
            stream.send(b"hi", 1)
            assert stream.receive(3, 1) + stream.receive(9, 1) + stream.receive(9, 1) == b"hello"
    assert sim.forwards == [("box", address, 80), ("box", "127.0.0.1", 80)]


def test_an_address_that_is_not_the_instances_is_never_asked_for(incus, sim, box):
    """Incus 7.5.1 would connect to it (its source)."""
    scope, _ = box
    for address in ("10.44.0.11", "::1", "127.0.0.2", "localhost"):
        with pytest.raises(ScopeError):
            incus.port_forward(scope, COPIED, "box", address, 8443)
    with pytest.raises(OwnershipError):
        incus.port_forward(scope, OURS, "box", "127.0.0.1", 80)
    assert sim.forwards == []


def test_a_port_that_refuses_says_so_in_incuss_words(incus, sim, box):
    scope, address = box
    sim.ports = lambda name, to, port: None
    with pytest.raises(IncusError, match="connection refused") as told:
        incus.port_forward(scope, COPIED, "box", address, 80)
    assert told.value.status == 500


@pytest.mark.parametrize("raised, becomes", [
    (httpcore.ReadTimeout("t"), TimeoutError), (httpcore.ReadError("r"), ConnectionError)])
def test_a_port_that_goes_silent_or_away_raises_as_a_socket_would(incus, sim, box, raised,
                                                                 becomes):
    scope, address = box
    sim.ports = lambda name, to, port: raised
    with incus.port_forward(scope, COPIED, "box", address, 80) as stream, \
            pytest.raises(becomes):
        stream.receive(10, 1)


# -- what Incus is doing --------------------------------------------------------------------------

def test_what_runs_on_some_objects_is_found_whoever_asked_for_it(incus, sim, scope):
    def on(kind, path, status="Running", project="default"):
        sim._operation(f"{kind} {path} {status}", {kind: [path]}, project=project)
        list(sim.operations.values())[-1]["status"] = status
    on("instances", "/1.0/instances/a")
    on("instances", "/1.0/instances/ab")
    on("instances", "/1.0/instances/a", status="Success")
    on("storage_volumes", "/1.0/storage-pools/corral/volumes/custom/v?project=default")
    on("storage_volumes", "/1.0/storage-pools/other/volumes/custom/v")
    found = incus.running_on(scope, ["a"], [("corral", "v")])
    assert [o.description.split()[1] for o in found] == [
        "/1.0/instances/a", "/1.0/storage-pools/corral/volumes/custom/v?project=default"]
    assert incus.running_on(scope, ["c"], []) == []
