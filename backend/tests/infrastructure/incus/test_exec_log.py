"""What an exec printed (`metadata.output`): its end is read, and the file is deleted from the
instance's volume. Incus itself keeps all of it and deletes none (lab/README.md)."""

import httpx
import pytest

from infrastructure.incus import (
    IncusClient,
    IncusUnreachable,
    Owner,
    OwnershipError,
    ScopeError,
)
from tests.infrastructure.incus.simulated import SimulatedIncus

OWNER = Owner("11111111-1111-4111-8111-111111111111", 1, service="db")
OTHER = Owner("22222222-2222-4222-8222-222222222222", 1, service="db")


@pytest.fixture
def sim():
    return SimulatedIncus()


def client(handler):
    return IncusClient(["https://192.0.2.10:8443"], client_cert="", client_key="",
                       server_cert="", transport=httpx.MockTransport(handler))


@pytest.fixture
def incus(sim):
    return client(sim)


@pytest.fixture
def scope(incus, sim):
    scope = incus.scope("default", target="node01")
    config = {"user.corral.stack": OWNER.stack, "user.corral.service": "db"}
    for name in ("shop-db", "shop-web"):
        sim.instances[("default", name)] = sim._instance(name, "default", config, {},
                                                         "container", "Running")
    return scope


@pytest.fixture
def printed(incus, scope, sim):
    """Run something that prints this, and get where Incus keeps it."""
    def printed(text):
        sim.exec_rules = lambda name, command: (1, "", text)
        return incus.wait(incus.exec(scope, OWNER, "shop-db", ["x"]), 5).metadata["output"]["1"]
    return printed


def test_only_the_end_is_asked_for(incus, scope, sim, printed):
    path = printed("a" * 5000 + "the end")
    assert incus.exec_log(scope, path, limit=10) == "aaathe end"
    assert sim.requests[-1].headers["Range"] == "bytes=-10"
    # The bytes are cut, and half a letter is no letter.
    assert incus.exec_log(scope, printed("ñandú"), limit=2) == "ú"
    assert incus.exec_log(scope, printed("ñandú"), limit=1) == "�"
    assert incus.exec_log(scope, printed(""), limit=10) == ""
    assert incus.exec_log(scope, path.replace("exec_1", "exec_9"), limit=10) == ""


def test_an_incus_that_answers_with_all_of_it_gives_the_end_too(sim, printed):
    path = printed("x")

    class Body(httpx.SyncByteStream):
        def __iter__(self):
            for number in range(50):
                yield bytes([97 + number % 26]) * 100_000

    def handler(request):
        if request.url.path == path:
            return httpx.Response(200, stream=Body())
        return sim(request)
    incus = client(handler)
    text = incus.exec_log(incus.scope("default"), path, limit=150_000)
    assert text == "w" * 50_000 + "x" * 100_000


def test_an_answer_that_is_cut_is_not_the_end(sim, printed):
    path = printed("x")

    class Cut(httpx.SyncByteStream):
        def __iter__(self):
            yield b"half of "
            raise httpx.ReadError("reset")
    incus = client(lambda request: httpx.Response(206, stream=Cut())
                   if request.url.path == path else sim(request))
    with pytest.raises(IncusUnreachable, match="was cut"):
        incus.exec_log(incus.scope("default"), path)


@pytest.mark.parametrize("path", [
    "/1.0/instances/shop-db/logs/lxc.log", "/1.0/instances/shop-db/logs/exec-output/../lxc.log",
    "/1.0/instances/shop-db", "/1.0/instances/shop-db/logs/exec-output/a?project=x",
    "/1.0/instances/a/b/logs/exec-output/x"])
def test_no_other_path_is_read_or_deleted(incus, scope, sim, path):
    before = len(sim.requests)
    with pytest.raises(ScopeError):
        incus.exec_log(scope, path)
    with pytest.raises(ScopeError):
        incus.delete_exec_log(scope, OWNER, "shop-db", path)
    assert len(sim.requests) == before


def test_it_is_deleted_only_from_the_stacks_own_instance(incus, scope, sim, printed):
    path = printed("x")
    with pytest.raises(OwnershipError):
        incus.delete_exec_log(scope, OTHER, "shop-db", path)
    with pytest.raises(ScopeError):
        incus.delete_exec_log(scope, OWNER, "shop-web", path)
    assert path in sim.logs
    incus.delete_exec_log(scope, OWNER, "shop-db", path)
    assert path not in sim.logs
    incus.delete_exec_log(scope, OWNER, "shop-db", path)        # it is gone, as was wanted
