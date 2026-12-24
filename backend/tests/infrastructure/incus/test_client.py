import base64
import json

import httpx
import pytest

from infrastructure.incus import (
    IncusClient,
    IncusError,
    IncusUnreachable,
    NotFound,
    Outcome,
    Owner,
    OwnershipError,
    PreconditionFailed,
    Scope,
    ScopeError,
    disk_usage,
)
from tests.infrastructure.incus.fake import STACK, FakeIncus, fixture

INSTANCES = {
    ("GET", "/1.0/instances"): "instance_list",
    ("GET", "/1.0/instances/fx-web"): "instance_get",
    ("GET", "/1.0/instances/fx-other"): "instance_get_unmanaged",
    ("GET", "/1.0/instances/nope"): "instance_not_found",
}
OWNER = Owner(stack=STACK, revision=1, service="web")
STRANGER = Owner(stack="22222222-2222-4222-8222-222222222222", revision=1, service="web")


def client_for(fake, addresses=("https://incus.test:8443",)):
    return IncusClient(list(addresses), client_cert="", client_key="", server_cert="",
                       transport=httpx.MockTransport(fake))


@pytest.fixture
def fake():
    return FakeIncus(INSTANCES)


@pytest.fixture
def incus(fake):
    return client_for(fake)


@pytest.fixture
def scope(incus):
    return incus.scope("default")


# -- scope: project and target are validated, then injected in one place ----------------------

def test_an_unknown_project_is_refused_before_anything_reads_it(incus):
    # Measured: listing instances in a missing project returns [] with HTTP 200.
    with pytest.raises(ScopeError, match="project 'nope' does not exist"):
        incus.scope("nope")


def test_an_unknown_member_is_refused(incus):
    with pytest.raises(ScopeError, match="member 'nope'"):
        incus.scope("default", target="nope")


def test_a_scope_cannot_be_made_by_hand():
    with pytest.raises(TypeError, match="made by IncusClient"):
        Scope(project="default")
    with pytest.raises(TypeError):
        Scope(all_projects=True)


def test_a_project_scoped_request_without_a_scope_is_refused(incus, fake):
    with pytest.raises(ScopeError, match="has no project Scope"):
        incus._request("GET", "/1.0/instances")
    assert fake.requests == []


@pytest.mark.parametrize("path,params", [
    ("/1.0/instances?project=default", None),
    ("/1.0/instances", {"project": "other"}),
    ("/1.0/instances", {"target": "node-02"}),
])
def test_project_and_target_cannot_be_smuggled_in(incus, scope, fake, path, params):
    sent_before = len(fake.requests)
    with pytest.raises(ScopeError):
        incus._request("GET", path, scope=scope, params=params)
    assert len(fake.requests) == sent_before


def test_an_all_projects_scope_reads_and_never_writes(incus, fake):
    everything = incus.all_projects()
    fake.routes[("GET", "/1.0/instances")] = "instances_all_projects"
    incus.list_instances(everything)
    assert fake.requests[-1].url.params["all-projects"] == "true"
    assert "project" not in fake.requests[-1].url.params
    with pytest.raises(ScopeError, match="read-only"):
        incus._request("DELETE", "/1.0/instances/fx-web", scope=everything)


def test_member_and_project_scopes_do_not_mix(incus, fake):
    member = incus.member_scope("corral-lab-2")
    with pytest.raises(ScopeError, match="no project Scope"):
        incus.get_instance(member, "fx-web")
    with pytest.raises(ScopeError, match="takes a member Scope"):
        incus.pool(incus.scope("default"), "looppool")


def test_every_scoped_request_carries_the_scope_exactly_once(incus, fake):
    scope = incus.scope("default", target="corral-lab-2")
    incus.get_instance(scope, "fx-web")
    request = fake.requests[-1]
    assert request.url.params.get_list("project") == ["default"]
    assert request.url.params.get_list("target") == ["corral-lab-2"]


def test_list_filters_by_target_because_incus_ignores_it(incus, fake):
    on_member = incus.list_instances(incus.scope("default", target="corral-lab-2"))
    assert {i["name"] for i in on_member} == {"fx-web", "fx-other"}
    fake.routes[("GET", "/1.0/cluster/members/node-09")] = "server"
    assert incus.list_instances(incus.scope("default", target="node-09")) == []


# -- reads ----------------------------------------------------------------------------------

def test_get_returns_config_and_etag(incus, scope):
    instance = incus.get_instance(scope, "fx-web")
    assert instance.config["user.corral.stack"] == STACK
    assert instance.etag


def test_absent_is_not_found_and_find_returns_none(incus, scope):
    with pytest.raises(NotFound):
        incus.get_instance(scope, "nope")
    assert incus.find_instance(scope, "nope") is None


# -- writes stamp ownership; destructive calls check it first --------------------------------

def test_create_stamps_the_owner_keys(scope, fake):
    fake.routes[("POST", "/1.0/instances")] = "instance_create"
    incus = client_for(fake)
    operation = incus.create_instance(scope, OWNER, "shop-web", source={"type": "none"},
                                      config={"limits.memory": "256MiB"})
    config = json.loads(fake.sent("POST")[-1].read())["config"]
    assert config == {"limits.memory": "256MiB", "user.corral.stack": STACK,
                      "user.corral.revision": "1", "user.corral.service": "web"}
    assert operation.path.startswith("/1.0/operations/")


@pytest.mark.parametrize("ephemeral", [False, True])
def test_create_says_whether_the_instance_outlives_its_stop(scope, fake, ephemeral):
    fake.routes[("POST", "/1.0/instances")] = "instance_create"
    client_for(fake).create_instance(scope, OWNER, "x", source={"type": "none"},
                                     ephemeral=ephemeral)
    assert json.loads(fake.sent("POST")[-1].read())["ephemeral"] is ephemeral


def test_create_refuses_ownership_keys_from_the_caller(incus, scope, fake):
    with pytest.raises(OwnershipError, match="written by the client"):
        incus.create_instance(scope, OWNER, "x", source={"type": "none"},
                              config={"user.corral.stack": STRANGER.stack})
    assert fake.sent("POST") == []


def test_delete_of_our_instance_rereads_then_deletes(incus, scope, fake):
    fake.routes[("DELETE", "/1.0/instances/fx-web")] = "instance_delete"
    operation = incus.delete_instance(scope, OWNER, "fx-web")
    assert [r.method for r in fake.requests[-2:]] == ["GET", "DELETE"]
    assert operation.id


@pytest.mark.parametrize("name,owner,reason", [
    ("fx-web", STRANGER, "belongs to stack"),     # another stack's object
    ("fx-other", OWNER, "unmanaged"),             # an object without keys
])
def test_delete_is_refused_when_the_keys_do_not_name_the_stack(incus, scope, fake, name, owner,
                                                                reason):
    fake.routes[("DELETE", f"/1.0/instances/{name}")] = "instance_delete"
    with pytest.raises(OwnershipError, match=reason):
        incus.delete_instance(scope, owner, name)
    assert fake.sent("DELETE") == []


def test_every_destructive_instance_call_is_guarded(incus, scope, fake):
    # Negative control for the guard as a whole: each one must refuse a stranger.
    for call in (
        lambda: incus.delete_instance(scope, STRANGER, "fx-web"),
        lambda: incus.change_instance_state(scope, STRANGER, "fx-web", "stop"),
        lambda: incus.update_instance_config(scope, STRANGER, "fx-web", {"limits.cpu": "2"}),
    ):
        with pytest.raises(OwnershipError):
            call()
    assert {r.method for r in fake.requests} == {"GET"}


def test_volume_delete_is_guarded(incus, scope, fake):
    fake.routes[("GET", "/1.0/storage-pools/default/volumes/custom/fx-data")] = "volume_get"
    fake.routes[("DELETE", "/1.0/storage-pools/default/volumes/custom/fx-data")] = "volume_delete"
    stranger = Owner(stack=STRANGER.stack, revision=1, volume="data")
    with pytest.raises(OwnershipError):
        incus.delete_volume(scope, stranger, "default", "fx-data")
    assert fake.sent("DELETE") == []
    incus.delete_volume(scope, Owner(stack=STACK, revision=1, volume="data"), "default", "fx-data")
    assert len(fake.sent("DELETE")) == 1


def test_config_update_is_atomic_with_the_ownership_read(incus, scope, fake):
    fake.routes[("PATCH", "/1.0/instances/fx-web")] = "instance_patch_stale_etag"
    with pytest.raises(PreconditionFailed):
        incus.update_instance_config(scope, OWNER, "fx-web", {"limits.cpu": "2"})
    patch = fake.sent("PATCH")[-1]
    assert patch.headers["If-Match"] == incus.get_instance(scope, "fx-web").etag


def test_incus_errors_surface_with_their_text(incus, scope, fake):
    fake.routes[("DELETE", "/1.0/instances/fx-web")] = "instance_delete_running"
    with pytest.raises(IncusError, match="Instance is running"):
        incus.delete_instance(scope, OWNER, "fx-web")


def test_an_error_never_carries_the_request_body(scope, fake):
    fake.routes[("POST", "/1.0/instances")] = "create_in_unknown_project"
    incus = client_for(fake)
    with pytest.raises(IncusError) as raised:
        incus.create_instance(scope, OWNER, "x", source={"type": "none"},
                              config={"environment.DB_PASSWORD": "hunter2"})
    assert "hunter2" not in str(raised.value)


# -- operations: the outcome is metadata.status; a vanished operation is unknown ---------------

@pytest.mark.parametrize("fixture_name,outcome", [
    ("operation_wait_success", Outcome.SUCCESS),
    ("operation_wait_failure", Outcome.FAILURE),
    ("operation_wait_running", Outcome.TIMED_OUT),   # HTTP 200 "Success" envelope, still Running
    ("operation_vanished", Outcome.VANISHED),        # 404: gone 5-8 s after finishing
])
def test_wait_outcomes(fake, fixture_name, outcome):
    from infrastructure.incus import Operation
    operation = Operation(id="op", path="/1.0/operations/op")
    fake.routes[("GET", "/1.0/operations/op/wait")] = fixture_name
    result = client_for(fake).wait(operation, timeout=5)
    assert result.outcome is outcome
    assert result.outcome.settled is (outcome in (Outcome.SUCCESS, Outcome.FAILURE))
    if outcome is Outcome.FAILURE:
        assert result.error == "The instance is already stopped"


# -- failover: only when nothing was sent ----------------------------------------------------

def test_failover_moves_on_when_a_member_cannot_be_reached(fake):
    def transport(request):
        if request.url.host == "down.test":
            raise httpx.ConnectError("refused", request=request)
        return fake(request)
    incus = IncusClient(["https://down.test:8443", "https://up.test:8443"], client_cert="",
                        client_key="", server_cert="", transport=httpx.MockTransport(transport))
    assert incus.server()["api_version"] == "1.0"
    incus.server()
    assert [r.url.host for r in fake.requests] == ["up.test", "up.test"]


def test_no_member_reachable_is_unreachable(fake):
    def refuse(request):
        raise httpx.ConnectError("refused", request=request)
    incus = IncusClient(["https://a.test", "https://b.test"], client_cert="", client_key="",
                        server_cert="", transport=httpx.MockTransport(refuse))
    with pytest.raises(IncusUnreachable, match="no member answered"):
        incus.server()


def test_a_lost_answer_is_unknown_and_never_resent(scope, fake):
    sent = []

    def lose(request):
        sent.append(request)
        raise httpx.ReadTimeout("lost", request=request)
    incus = IncusClient(["https://a.test", "https://b.test"], client_cert="", client_key="",
                        server_cert="", transport=httpx.MockTransport(lose))
    with pytest.raises(IncusUnreachable, match="outcome is unknown"):
        incus.create_instance(scope, OWNER, "x", source={"type": "none"})
    assert len(sent) == 1


# -- volume state: read on the member that holds the volume ------------------------------------

STATE = "/1.0/storage-pools/default/volumes/custom/b-data/state"


def test_a_targeted_volume_state_is_read_on_its_member(fake):
    fake.routes[("GET", STATE)] = "state_default_b-data"
    incus = client_for(fake)
    state = incus.volume_state(incus.scope("default", target="corral-lab-2"), "default", "custom",
                               "b-data")
    assert state["usage"]["total"] > 0
    request = fake.requests[-1]
    assert request.url.path == STATE
    assert (request.url.host, request.url.port) == ("10.42.0.190", 8443)
    assert request.url.params["target"] == "corral-lab-2"


def test_an_untargeted_volume_state_goes_where_everything_else_does(fake):
    fake.routes[("GET", STATE)] = "state_default_b-data"
    incus = client_for(fake)
    incus.volume_state(incus.scope("default"), "default", "custom", "b-data")
    assert fake.requests[-1].url.host == "incus.test"


def test_a_member_that_cannot_be_reached_is_not_replaced_by_another(fake):
    def transport(request):
        if request.url.host == "10.42.0.190":
            raise httpx.ConnectError("refused", request=request)
        return fake(request)
    incus = IncusClient(["https://a.test:8443", "https://b.test:8443"], client_cert="",
                        client_key="", server_cert="", transport=httpx.MockTransport(transport))
    scope = incus.scope("default", target="corral-lab-2")
    with pytest.raises(IncusUnreachable, match="10.42.0.190"):
        incus.volume_state(scope, "default", "custom", "b-data")
    assert all(r.url.path != STATE for r in fake.requests)


# -- files, exec, profiles, networks (PLAN 2.3) -------------------------------------------------

SYNC_EMPTY = {"http_status": 200, "body": {"type": "sync", "status": "Success",
                                           "status_code": 200, "metadata": {}}}


def test_profiles_are_sent_only_when_stated(scope, fake):
    fake.routes[("POST", "/1.0/instances")] = "instance_create"
    incus = client_for(fake)
    incus.create_instance(scope, OWNER, "a", source={"type": "none"})
    incus.create_instance(scope, OWNER, "b", source={"type": "none"}, profiles=[])
    first, second = (json.loads(r.content) for r in fake.sent("POST"))
    assert "profiles" not in first          # Incus applies the project's default profile
    assert second["profiles"] == []         # exactly no profile


def test_a_file_is_written_after_the_owner_is_read_and_travels_in_the_body(incus, scope, fake):
    fake.routes[("POST", "/1.0/instances/fx-web/files")] = SYNC_EMPTY
    incus.push_file(scope, OWNER, "fx-web", "/etc/app.conf", b"password = s3cr3t\n",
                    mode="0640", uid=33, gid=33)
    read, write = fake.requests[-2], fake.requests[-1]
    assert (read.method, read.url.path) == ("GET", "/1.0/instances/fx-web")
    assert write.url.params["path"] == "/etc/app.conf"
    assert write.url.params["project"] == "default"
    assert write.content == b"password = s3cr3t\n"
    assert (write.headers["X-Incus-mode"], write.headers["X-Incus-uid"],
            write.headers["X-Incus-type"]) == ("0640", "33", "file")
    assert b"s3cr3t" not in str(write.url).encode()


def test_files_and_exec_refuse_an_object_that_is_not_the_stacks(incus, scope, fake):
    for call in (lambda: incus.push_file(scope, OWNER, "fx-other", "/x", b"x"),
                 lambda: incus.exec(scope, OWNER, "fx-other", ["true"]),
                 lambda: incus.push_file(scope, STRANGER, "fx-web", "/x", b"x"),
                 lambda: incus.exec(scope, STRANGER, "fx-web", ["true"])):
        with pytest.raises(OwnershipError):
            call()
    assert fake.sent("POST") == []


def test_exec_runs_non_interactive_and_records_output(incus, scope, fake):
    fake.routes[("POST", "/1.0/instances/fx-web/exec")] = "instance_start"
    operation = incus.exec(scope, OWNER, "fx-web", ["pg_isready", "-U", "postgres"],
                           environment={"PGPASSWORD": "s3cr3t"})
    body = json.loads(fake.sent("POST")[-1].content)
    assert body["command"] == ["pg_isready", "-U", "postgres"]
    assert body["interactive"] is False and body["wait-for-websocket"] is False
    assert body["record-output"] is True
    assert body["environment"] == {"PGPASSWORD": "s3cr3t"}
    assert operation.id


def test_a_network_is_read_in_a_project(incus, scope, fake):
    with pytest.raises(ScopeError, match="has no project Scope"):
        incus.network(None, "incusbr0")
    fake.routes[("GET", "/1.0/networks/incusbr0")] = {
        "http_status": 200, "body": {"type": "sync", "metadata": {
            "name": "incusbr0", "type": "bridge", "managed": True,
            "config": {"dns.domain": "incus"}}}}
    network = incus.network(scope, "incusbr0")
    assert network.data["managed"] is True
    assert fake.requests[-1].url.params["project"] == "default"


# -- the unmanaged guard (ADR 0015) ----------------------------------------------------------

def test_the_unmanaged_target_reaches_only_instances_without_keys(incus, scope, fake):
    from infrastructure.incus import UNMANAGED
    fake.routes[("DELETE", "/1.0/instances/fx-other")] = "instance_delete"
    with pytest.raises(OwnershipError, match="act through the stack"):
        incus.delete_instance(scope, UNMANAGED, "fx-web")         # a stack's instance
    assert fake.sent("DELETE") == []
    operation = incus.delete_instance(scope, UNMANAGED, "fx-other")
    assert operation.id and [r.method for r in fake.requests[-2:]] == ["GET", "DELETE"]


def test_an_unmanaged_create_carries_no_corral_key_and_smuggles_none(incus, scope, fake):
    from infrastructure.incus import UNMANAGED
    with pytest.raises(OwnershipError, match="written by the client"):
        incus.create_instance(scope, UNMANAGED, "x", source={"type": "none"},
                              config={"user.corral.stack": STACK})
    assert fake.sent("POST") == []
    with pytest.raises(NotFound):       # the fake has no POST route; the body is what matters
        incus.create_instance(scope, UNMANAGED, "x", source={"type": "none"},
                              config={"limits.cpu": "1"})
    assert json.loads(fake.sent("POST")[0].content)["config"] == {"limits.cpu": "1"}


def test_a_disk_usage_incus_cannot_measure_is_unknown_not_a_size():
    assert disk_usage({"total": 10 * 2**30, "usage": -1}) is None    # root disk on a dir pool
    assert disk_usage({"usage": None}) is None and disk_usage(None) is None
    assert disk_usage({"usage": 0}) == 0
    assert disk_usage({"usage": 300 * 2**20}) == 300 * 2**20


def _console(status, body, content_type="application/json"):
    def answer(request):
        if request.url.path == "/1.0/projects/default":
            return httpx.Response(200, json={"type": "sync", "metadata": {"name": "default"}})
        assert request.url.path == "/1.0/instances/web/console"
        return httpx.Response(status, content=body, headers={"content-type": content_type})
    incus = client_for(answer)
    return incus, incus.scope("default")


def test_an_empty_console_log_is_empty_text_not_an_error():
    # Incus answers an empty log with 200, application/json and no body (measured on gb).
    incus, scope = _console(200, b"")
    assert incus.console_log(scope, "web") == ""
    incus, scope = _console(200, b"booted\n")
    assert incus.console_log(scope, "web") == "booted\n"


def test_a_console_log_error_is_raised_by_its_code():
    error = json.dumps({"type": "error", "error_code": 404, "error": "Instance not found"})
    incus, scope = _console(404, error.encode())
    with pytest.raises(NotFound, match="Instance not found"):
        incus.console_log(scope, "web")


# -- join tokens (recorded on the lab, 2026-10-13) --------------------------------------------

def test_a_join_token_is_what_incus_cluster_add_prints():
    fake = FakeIncus({("POST", "/1.0/cluster/members"): "join_token_create"})
    token = client_for(fake).create_join_token("corral-lab-2")
    decoded = base64.b64decode(token.token)
    meta = fixture("join_token_create")["body"]["metadata"]["metadata"]
    # api.ClusterMemberJoinToken, in its field order, compact like Go's json.Marshal
    assert decoded == json.dumps({
        "server_name": "corral-lab-2", "fingerprint": meta["fingerprint"],
        "addresses": ["10.42.0.51:8443"], "secret": meta["secret"],
        "expires_at": meta["expiresAt"]}, separators=(",", ":")).encode()
    assert (token.name, token.expires_at) == ("corral-lab-2", meta["expiresAt"])
    assert json.loads(fake.sent("POST")[0].read()) == {"server_name": "corral-lab-2"}


def test_pending_joins_are_the_running_token_operations_without_their_secret():
    fake = FakeIncus({("GET", "/1.0/operations"): "operations_tokens"})
    pending = client_for(fake).join_tokens()
    assert pending == [{"name": "corral-lab-2", "expires_at": "2026-10-13T10:07:45.000727443Z",
                        "created_at": "2026-10-13T07:07:45.006283335Z"}]   # not the cancelled one
    assert "secret" not in json.dumps(pending)


def test_revoking_deletes_only_the_running_token_of_that_name():
    running = "6bc0236a-2858-431e-a581-f16ae4181834"
    fake = FakeIncus({("GET", "/1.0/operations"): "operations_tokens",
                      ("DELETE", f"/1.0/operations/{running}"): "join_token_revoke"})
    incus = client_for(fake)
    assert incus.revoke_join_token("someone-else") is False
    assert fake.sent("DELETE") == []
    assert incus.revoke_join_token("corral-lab-2") is True
    assert [r.url.path for r in fake.sent("DELETE")] == [f"/1.0/operations/{running}"]


def test_a_sysfs_file_is_read_as_far_as_it_goes():
    # Incus declares a sysfs file's stat size (4096) and closes after the real bytes.
    from tests.infrastructure.incus.simulated import SimulatedIncus
    sim = SimulatedIncus()
    sim.add_unmanaged("caddy")
    path = "/sys/bus/pci/devices/0000:2b:00.0/hwmon/hwmon3/temp1_input"
    sim.files[("default", "caddy", path)] = {"content": b"55000\n", "mode": None, "uid": None,
                                             "gid": None}
    incus = client_for(sim)
    scope = incus.scope("default")
    with pytest.raises(IncusUnreachable):
        incus.read_file(scope, "caddy", path)
    assert incus.read_pseudo_file(scope, "caddy", path) == b"55000\n"
    assert incus.read_pseudo_file(scope, "caddy", path + "-missing") is None
    assert incus.read_pseudo_file(scope, "caddy", "/sys/bus/pci/devices/0000:2b:00.0/hwmon/") \
        == ["hwmon3"]
