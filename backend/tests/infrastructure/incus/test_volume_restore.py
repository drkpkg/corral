"""What a restore asks of the client (ADR 0020, "As built: step 3"): import a volume from an
archive, rename one, and change what one is to its stack. All guarded."""

import http.server
import threading

import httpx
import pytest

from domains.backups import archive, rewrite
from infrastructure.incus import (
    IncusClient,
    IncusError,
    Outcome,
    Owner,
    OwnershipError,
    PreconditionFailed,
    ScopeError,
)
from infrastructure.incus.ownership import REPLACED_KEY, RESTORE_KEY, ROLE_KEY, STACK_KEY
from tests.infrastructure.incus.simulated import IMPORTING, SimulatedIncus

STACK, OTHER = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
R, R2 = "aaaaaaaa-0000-4000-8000-000000000001", "bbbbbbbb-0000-4000-8000-000000000002"
CURRENT = Owner(STACK, 3, volume="data")
INCOMING = Owner(STACK, 3, restore=R, role="data")
KEPT = Owner(STACK, 3, replaced=R, role="data")
VOLUME_KEY = "user.corral.volume"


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
def scope(incus, sim):
    scope = incus.scope("default", target="node01")
    incus.create_volume(scope, CURRENT, "corral", "shop-data", size="2GiB")
    sim.volumes[("default", "corral", "shop-data")]["data"] = b"rows"
    sim.volumes[("default", "corral", "stray")] = {"config": {}}
    return scope


def exported(incus, scope) -> list[bytes]:
    """The archive of the stack's volume, as a backup holds it."""
    backup = Owner(STACK, 3, backup="b1")
    incus.snapshot_volume(scope, CURRENT, "corral", "shop-data", "s1")
    incus.wait(incus.copy_volume_snapshot(scope, backup, "corral", "shop-data", "s1", "copy"), 5)
    chunks = list(incus.export_volume(scope, backup, "corral", "copy"))
    incus.delete_volume(scope, backup, "corral", "copy")
    return chunks


def body(chunks, name):
    """What the restore gives the client: the archive, with its index rewritten for the keys the
    client says."""
    data = b"".join(chunks)
    expected = archive.copy(iter(chunks))

    def make(keys):
        return rewrite.stream(iter([data]), lambda text: rewrite.index(
            text, name=name, keys=keys, size="2GiB", idmap=None), expected)
    return make


def volume(sim, name):
    return sim.volumes.get(("default", "corral", name))


def posts(sim, since=0):
    return [r for r in sim.requests[since:] if r.method not in ("GET",)]


# -- import ---------------------------------------------------------------------------------------

def test_an_import_makes_the_restores_volume_on_its_member(incus, scope, sim):
    chunks = exported(incus, scope)
    target = incus.scope("default", target="node02")
    before = len(sim.requests)
    operation = incus.import_volume(target, INCOMING, "corral", "in-0", body(chunks, "in-0"))
    assert operation.description == IMPORTING
    assert incus.wait(operation, 5).outcome is Outcome.SUCCESS

    made = volume(sim, "in-0")
    assert made["data"] == b"rows" and made["location"] == "node02"
    assert made["config"] == {**INCOMING.keys(), "size": "2GiB"}
    assert VOLUME_KEY not in made["config"]         # never born as the stack's volume
    (request,) = posts(sim, before)
    # To the member's own address, naming it, and with nothing that Incus would read as a type.
    assert request.url.host == "192.0.2.11" and request.url.params["target"] == "node02"
    assert request.url.path == "/1.0/storage-pools/corral/volumes/custom"
    assert request.headers["Content-Type"] == "application/octet-stream"
    assert request.headers["X-Incus-name"] == "in-0" and "X-Incus-type" not in request.headers


def test_nothing_is_imported_as_the_stacks_own_volume(incus, scope, sim):
    """An owner that names no restore would make a volume plans take for the stack's, while Incus
    still lists it half made."""
    chunks = exported(incus, scope)
    before = len(sim.requests)
    for owner in (CURRENT, Owner(STACK, 3), KEPT):
        with pytest.raises(OwnershipError, match="belongs to a restore"):
            incus.import_volume(scope, owner, "corral", "in-0", body(chunks, "in-0"))
    assert not posts(sim, before) and volume(sim, "in-0") is None


def test_an_import_refuses_a_name_that_is_taken_on_any_member(incus, scope, sim):
    """Incus checks the name on the target member only (lab, 2026-12-23)."""
    chunks = exported(incus, scope)
    sim.volumes[("default", "corral", "in-0")] = {"config": {}, "location": "node02"}
    before = len(sim.requests)
    with pytest.raises(OwnershipError, match="already exists .*node02"):
        incus.import_volume(scope, INCOMING, "corral", "in-0", body(chunks, "in-0"))
    assert not posts(sim, before)


def test_an_import_names_its_project_and_its_member(incus, scope, sim):
    chunks = exported(incus, scope)
    with pytest.raises(ScopeError):
        incus.import_volume(incus.scope("default"), INCOMING, "corral", "in-0",
                            body(chunks, "in-0"))
    assert volume(sim, "in-0") is None


def test_a_running_import_is_found_by_the_volume_it_makes(incus, scope, sim):
    """For an import Incus accepted and nobody recorded: its operation names the volume and the
    member, and every member lists it (lab, 2026-12-23)."""
    chunks = exported(incus, scope)
    target = incus.scope("default", target="node02")
    assert incus.find_volume_import(target, "corral", "in-0") is None
    sim.hold.add(IMPORTING)
    asked = incus.import_volume(target, INCOMING, "corral", "in-0", body(chunks, "in-0"))
    found = incus.find_volume_import(target, "corral", "in-0")
    assert (found.id, found.path, found.description) == (asked.id, asked.path, IMPORTING)
    listing = sim.requests[-1]
    assert listing.url.path == "/1.0/operations" and listing.url.params["project"] == "default"
    assert incus.wait(found, 1).outcome is Outcome.TIMED_OUT

    # Not the import of another volume, nor one on another member.
    assert incus.find_volume_import(target, "corral", "in-1") is None
    assert incus.find_volume_import(scope, "corral", "in-0") is None
    with pytest.raises(ScopeError):
        incus.find_volume_import(incus.scope("default"), "corral", "in-0")
    # Not another kind of work on the same volume, and not an import that has ended.
    running = sim.operations[asked.id]
    running["description"] = "Copying storage volume"
    assert incus.find_volume_import(target, "corral", "in-0") is None
    running.update(description=IMPORTING, status="Success")
    assert incus.find_volume_import(target, "corral", "in-0") is None


def test_a_members_own_server_keys_are_read_from_that_member(incus, sim):
    """`storage.backups_volume` is set for one member, and says where it spools an import."""
    sim.server_config["node02"] = {"storage.backups_volume": "corral/spool"}
    assert incus.server_config(incus.member_scope("node02")) == {
        "storage.backups_volume": "corral/spool"}
    assert sim.requests[-1].url.params["target"] == "node02"
    assert incus.server_config(incus.member_scope("node01")) == {}


def test_an_archive_that_stops_leaves_nothing_and_says_why(incus, scope, sim):
    chunks = exported(incus, scope)
    damaged = [b"".join(chunks)[:-1] + b"\x01"]
    with pytest.raises(archive.BrokenArchive):
        incus.import_volume(scope, INCOMING, "corral", "in-0", lambda keys: rewrite.stream(
            iter(damaged), lambda text: rewrite.index(text, name="in-0", keys=keys, size="2GiB",
                                                      idmap=None),
            archive.copy(iter(chunks))))
    assert volume(sim, "in-0") is None
    assert IMPORTING not in {o["description"] for o in sim.operations.values()}


class _Recorder(http.server.BaseHTTPRequestHandler):
    """Enough of Incus for one import, over a real socket: it records what the upload's
    connection carried, and whether the chunked body got its end."""
    protocol_version = "HTTP/1.1"
    seen: dict = {}

    def log_message(self, *args):
        pass

    def _json(self, metadata):
        payload = httpx.Response(200, json={"type": "sync", "metadata": metadata}).content
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if "/cluster/members/" in self.path:
            return self._json({"server_name": "node01", "url": self.seen["url"]})
        if self.path.startswith("/1.0/storage-pools/corral/volumes"):
            return self._json([])
        return self._json({})

    def do_POST(self):
        self.seen["encoding"] = self.headers.get("Transfer-Encoding")
        received, ended = b"", False
        while True:
            size = self.rfile.readline()
            if not size:
                break                               # the connection was closed
            length = int(size.strip() or b"0", 16)
            if length == 0:
                ended = True
                break
            received += self.rfile.read(length)
            self.rfile.readline()
        self.seen.update(received=received, ended=ended)
        self.seen["done"].set()
        if ended:
            self.rfile.readline()
            self._json({})


@pytest.fixture
def wire():
    """A client on a real connection, and what the server saw of an upload."""
    seen = {"done": threading.Event()}
    handler = type("Handler", (_Recorder,), {"seen": seen})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    seen["url"] = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = IncusClient([seen["url"]], client_cert="", client_key="", server_cert="",
                         transport=httpx.HTTPTransport())
    yield client, seen
    client.close()
    server.shutdown()
    server.server_close()


def test_a_body_that_raises_closes_the_connection_without_the_archives_end(wire):
    """Incus takes the end of the request for the end of the archive (lab, 2026-12-23), so a
    request whose body stopped must never be ended properly."""
    incus, seen = wire

    def stops(keys):
        yield b"first"
        yield b"second"
        raise archive.BrokenArchive("the backup is not what was stored")

    with pytest.raises(archive.BrokenArchive):
        incus.import_volume(incus.scope("default", target="node01"), INCOMING, "corral", "in-0",
                            stops)
    assert seen["done"].wait(5)
    assert seen["encoding"] == "chunked"
    assert seen["received"] == b"firstsecond" and seen["ended"] is False


def test_a_whole_body_is_ended(wire):
    incus, seen = wire
    with pytest.raises(Exception, match="no operation"):
        incus.import_volume(incus.scope("default", target="node01"), INCOMING, "corral", "in-0",
                            lambda keys: iter([b"first", b"second"]))
    assert seen["received"] == b"firstsecond" and seen["ended"] is True


# -- rename ---------------------------------------------------------------------------------------

def test_a_rename_moves_the_volume_and_a_stopped_instances_device(incus, scope, sim):
    sim.instances[("default", "shop-db")] = sim._instance(
        "shop-db", "default", {STACK_KEY: STACK},
        {"vol-data": {"type": "disk", "pool": "corral", "source": "shop-data", "path": "/d"}},
        "container")
    incus.rename_volume(scope, CURRENT, "corral", "shop-data", "kept-0")
    assert volume(sim, "shop-data") is None and volume(sim, "kept-0")["data"] == b"rows"
    assert sim.instance("shop-db")["devices"]["vol-data"]["source"] == "kept-0"


@pytest.mark.parametrize("config, owner", [
    ({**CURRENT.keys(), RESTORE_KEY: R}, CURRENT),          # more than the stack's volume
    ({**INCOMING.keys(), ROLE_KEY: "logs"}, INCOMING),      # this restore's, for another volume
    ({**CURRENT.keys(), VOLUME_KEY: "logs"}, CURRENT),      # the stack's other volume
    (Owner(STACK, 3).keys(), CURRENT),                      # the stack's, with no role
    (Owner(STACK, 3, restore=R2, role="data").keys(), INCOMING),    # another restore's
    (Owner(OTHER, 3, volume="data").keys(), CURRENT),       # another stack's
    ({}, CURRENT),                                          # nobody's
])
def test_a_rename_and_a_retag_act_only_on_the_volume_expected(incus, scope, sim, config, owner):
    sim.volumes[("default", "corral", "subject")] = {"config": dict(config)}
    before = len(sim.requests)
    with pytest.raises(OwnershipError):
        incus.rename_volume(scope, owner, "corral", "subject", "moved")
    with pytest.raises(OwnershipError):
        incus.retag_volume(scope, owner, "corral", "subject", KEPT)
    assert not posts(sim, before) and volume(sim, "subject")["config"] == config


def test_the_revision_alone_does_not_make_a_volume_another(incus, scope, sim):
    """A volume keeps the revision it was made at, and the stack moves on."""
    incus.rename_volume(scope, Owner(STACK, 9, volume="data"), "corral", "shop-data", "kept-0")
    assert volume(sim, "kept-0") is not None


def test_a_rename_refuses_a_name_that_is_taken_on_any_member(incus, scope, sim):
    sim.volumes[("default", "corral", "kept-0")] = {"config": {}, "location": "node02"}
    before = len(sim.requests)
    with pytest.raises(OwnershipError, match="already exists"):
        incus.rename_volume(scope, CURRENT, "corral", "shop-data", "kept-0")
    assert not posts(sim, before) and volume(sim, "shop-data") is not None


def test_a_rename_and_a_retag_name_their_member(incus, scope, sim):
    everywhere = incus.scope("default")
    with pytest.raises(ScopeError):
        incus.rename_volume(everywhere, CURRENT, "corral", "shop-data", "kept-0")
    with pytest.raises(ScopeError):
        incus.retag_volume(everywhere, CURRENT, "corral", "shop-data", KEPT)


# -- retag ----------------------------------------------------------------------------------------

def test_a_retag_replaces_the_roles_and_keeps_the_rest(incus, scope, sim):
    held = volume(sim, "shop-data")
    held["config"]["volatile.idmap.last"] = "[]"
    held["description"] = "the shop's rows"
    incus.retag_volume(scope, CURRENT, "corral", "shop-data", KEPT)
    assert held["config"] == {**KEPT.keys(), "size": "2GiB", "volatile.idmap.last": "[]"}
    assert VOLUME_KEY not in held["config"] and held["config"][REPLACED_KEY] == R
    assert held["description"] == "the shop's rows"


def test_a_retag_is_one_with_the_read_that_checked_the_volume(incus, scope, sim):
    """What changed the volume after the check is not overwritten: If-Match."""
    held = volume(sim, "shop-data")

    def another_writer():
        held["config"][RESTORE_KEY] = R2
        held["version"] = held.get("version", 1) + 1
    sim.after_volume_read = another_writer
    with pytest.raises(PreconditionFailed):
        incus.retag_volume(scope, CURRENT, "corral", "shop-data", KEPT)
    assert held["config"][RESTORE_KEY] == R2 and REPLACED_KEY not in held["config"]


def test_a_retag_is_refused_when_the_volume_comes_without_an_etag(incus, scope, sim):
    """Without one, the write would not be one with the read that checked the keys."""
    sim.no_volume_etag = True
    before = len(sim.requests)
    with pytest.raises(IncusError, match="without an ETag"):
        incus.retag_volume(scope, CURRENT, "corral", "shop-data", KEPT)
    assert not posts(sim, before) and volume(sim, "shop-data")["config"][VOLUME_KEY] == "data"


def test_a_retag_incus_answered_and_did_not_apply_is_not_taken_for_done(incus, scope, sim):
    sim.ignore_volume_put = True
    with pytest.raises(OwnershipError, match="shop-data"):
        incus.retag_volume(scope, CURRENT, "corral", "shop-data", KEPT)
    assert volume(sim, "shop-data")["config"][VOLUME_KEY] == "data"


def test_a_retag_stays_inside_the_stack(incus, scope, sim):
    before = len(sim.requests)
    with pytest.raises(OwnershipError, match="stays in stack"):
        incus.retag_volume(scope, CURRENT, "corral", "shop-data", Owner(OTHER, 3, volume="data"))
    assert len(sim.requests) == before


def test_a_retag_whose_answer_was_lost_is_done(incus, scope, sim):
    sim.lose_answer["retag"] = 1
    with pytest.raises(Exception, match="."):
        incus.retag_volume(scope, CURRENT, "corral", "shop-data", KEPT)
    assert volume(sim, "shop-data")["config"][REPLACED_KEY] == R
    with pytest.raises(OwnershipError):         # and the same call again finds another volume
        incus.retag_volume(scope, CURRENT, "corral", "shop-data", KEPT)


# -- the guard ------------------------------------------------------------------------------------

@pytest.mark.parametrize("config", [
    CURRENT.keys(),                                         # the stack's own volume
    Owner(STACK, 3, restore=R2, role="data").keys(),        # another restore's
    KEPT.keys(),                                            # what this restore kept
])
def test_a_restore_reaches_only_what_it_imported(incus, scope, sim, config):
    sim.volumes[("default", "corral", "subject")] = {"config": dict(config)}
    with pytest.raises(OwnershipError, match="was not imported by restore"):
        incus.delete_volume(scope, Owner(STACK, 0, restore=R), "corral", "subject")
    assert volume(sim, "subject") is not None


@pytest.mark.parametrize("config", [
    CURRENT.keys(),
    Owner(STACK, 3, replaced=R2, role="data").keys(),       # kept by another restore
    INCOMING.keys(),
])
def test_a_clear_reaches_only_what_its_restore_kept(incus, scope, sim, config):
    sim.volumes[("default", "corral", "subject")] = {"config": dict(config)}
    with pytest.raises(OwnershipError, match="was not kept by restore"):
        incus.delete_volume(scope, Owner(STACK, 0, replaced=R), "corral", "subject")
    assert volume(sim, "subject") is not None


def test_what_a_restore_owns_can_be_deleted(incus, scope, sim):
    for name, owner in (("in-0", INCOMING), ("kept-0", KEPT)):
        sim.volumes[("default", "corral", name)] = {"config": dict(owner.keys())}
    incus.delete_volume(scope, Owner(STACK, 0, restore=R), "corral", "in-0")
    incus.delete_volume(scope, Owner(STACK, 0, replaced=R), "corral", "kept-0")
    assert volume(sim, "in-0") is None and volume(sim, "kept-0") is None
