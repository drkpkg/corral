import json

import httpx
import pytest

from domains.cluster.connection import TRANSPORT
from domains.cluster.models import Cluster
from infrastructure.database import db
from tests.infrastructure.incus.fake import FakeIncus, fixture

pytestmark = pytest.mark.postgres

LAB_CERT = fixture("server")["body"]["metadata"]["environment"]["certificate"]
ADMIN = {"X-Test-As": "ana@HOME.EXAMPLE.LOCAL:admin"}
VIEWER = {"X-Test-As": "eva@HOME.EXAMPLE.LOCAL:viewer"}
REGISTRATION = {"name": "home", "addresses": ["https://192.0.2.10:18443"],
                "server_certificate": LAB_CERT, "client_certificate": LAB_CERT,
                "client_key": "-----BEGIN PRIVATE KEY-----not-a-real-key", "domain":
                "home.example.local"}
M = "corral-lab-2"
POOLS = {
    ("GET", "/1.0/storage-pools"): "pools",
    ("GET", "/1.0/instances"): "instances_all_projects",
    ("GET", "/1.0/projects/team-b"): "project_default",
    **{("GET", f"/1.0/storage-pools/{p}"): f"pool_{p}" for p in ("default", "dirpool")},
    ("GET", "/1.0/storage-pools/looppool"): ["pool_looppool", "pool_looppool"],
    **{("GET", f"/1.0/storage-pools/{p}/resources"): f"pool_{p}_resources"
       for p in ("default", "dirpool", "looppool")},
    **{("GET", f"/1.0/storage-pools/{p}/volumes"): f"pool_{p}_volumes"
       for p in ("default", "dirpool", "looppool")},
    ("GET", "/1.0/storage-pools/dirpool/volumes/container/gb-like/state"): "state_dirpool_gb-like",
    ("GET", "/1.0/storage-pools/looppool/volumes/custom/nosize/state"): "state_looppool_nosize",
    ("GET", "/1.0/storage-pools/default/volumes/custom/b-data/state"): "state_default_b-data",
    ("GET", "/1.0/networks"): {"http_status": 200, "body": {
        "type": "sync", "status": "Success", "status_code": 200, "metadata": [
            {"name": "incusbr0", "type": "bridge", "managed": True,
             "config": {"ipv4.address": "10.42.0.1/24"}},
            {"name": "enp5s0", "type": "physical", "managed": False, "config": {}}]}},
}


@pytest.fixture
def fake(db_app):
    fake = FakeIncus(POOLS)
    db_app.extensions[TRANSPORT] = httpx.MockTransport(fake)
    return fake


@pytest.fixture
def api(db_app, fake):
    return db_app.test_client()


@pytest.fixture
def registered(api):
    response = api.post("/api/v1/cluster", json=REGISTRATION, headers=ADMIN)
    assert response.status_code == 201, response.get_json()
    return response.get_json()


# -- nothing is reachable without a principal (negative control for require_role) ------------

@pytest.mark.parametrize("method,path", [
    ("get", "/api/v1/cluster"), ("post", "/api/v1/cluster"),
    ("get", "/api/v1/cluster/members"), ("get", "/api/v1/cluster/pools"),
    ("get", "/api/v1/cluster/inventory"), ("post", "/api/v1/cluster/certificate-probe"),
    ("put", "/api/v1/cluster/pools/looppool/members/x/backing"),
    ("post", "/api/v1/cluster/pools/looppool/members/x/grow"),
])
def test_every_cluster_endpoint_needs_a_principal(api, method, path):
    assert getattr(api, method)(path, json={}).status_code == 401


def test_a_viewer_cannot_register(api):
    assert api.post("/api/v1/cluster", json=REGISTRATION, headers=VIEWER).status_code == 403


# -- registration -----------------------------------------------------------------------------

def test_register_pins_the_certificate_encrypts_the_key_and_learns_members(api, registered,
                                                                          db_app):
    assert registered["addresses"] == ["https://192.0.2.10:18443", "https://10.42.0.190:8443"]
    assert registered["domain"] == "home.example.local"
    assert "client_key" not in json.dumps(registered)
    with db_app.app_context():
        cluster = db.session.execute(db.select(Cluster)).scalar_one()
        assert "not-a-real-key" not in cluster.client_key_encrypted
    assert api.get("/api/v1/cluster", headers=VIEWER).get_json()["name"] == "home"


def test_only_one_cluster(api, registered):
    response = api.post("/api/v1/cluster", json=REGISTRATION, headers=ADMIN)
    assert response.status_code == 409


@pytest.mark.parametrize("change,title", [
    ({"auth": "untrusted"}, "Client certificate not trusted"),
    ({"environment": {"server_clustered": False}}, "Not a cluster"),
])
def test_register_refuses_an_untrusted_or_unclustered_server(api, fake, change, title):
    record = fixture("server")
    record["body"]["metadata"].update(change)
    fake.routes[("GET", "/1.0")] = record
    response = api.post("/api/v1/cluster", json=REGISTRATION, headers=ADMIN)
    assert response.status_code == 422
    assert response.get_json()["title"] == title


def test_register_refuses_a_server_without_a_required_extension(api, fake):
    record = fixture("server")
    meta = record["body"]["metadata"]
    meta["api_extensions"] = [e for e in meta["api_extensions"] if e != "warnings"]
    fake.routes[("GET", "/1.0")] = record
    response = api.post("/api/v1/cluster", json=REGISTRATION, headers=ADMIN)
    assert response.status_code == 422
    assert response.get_json()["title"] == "Incus lacks API extensions corral needs"
    assert "warnings" in response.get_json()["detail"]


def test_register_refuses_a_plain_http_address(api):
    body = {**REGISTRATION, "addresses": ["http://192.0.2.10:8443"]}
    assert api.post("/api/v1/cluster", json=body, headers=ADMIN).status_code == 422


# -- live reads -------------------------------------------------------------------------------

def test_members_and_quorum(api, registered):
    body = api.get("/api/v1/cluster/members", headers=VIEWER).get_json()
    assert body["members"][0]["name"] == M
    assert body["quorum"]["tolerance"] == 0


def test_an_unreachable_cluster_reads_as_unknown(api, registered, fake):
    fake.routes[("GET", "/1.0/cluster/members")] = httpx.ConnectError("refused")
    response = api.get("/api/v1/cluster/members", headers=VIEWER)
    assert response.status_code == 200
    assert response.get_json()["status"] == "unknown"
    assert response.get_json()["members"] is None


def test_pools_book_against_real_capacity(api, registered):
    pools = {p["pool"]: p for p in api.get("/api/v1/cluster/pools",
                                           headers=VIEWER).get_json()["pools"]}
    assert pools["dirpool"]["booked"] == 3 * 2**30 and not pools["dirpool"]["quota_enforced"]
    assert pools["looppool"]["booked"] is None
    assert pools["looppool"]["unknown_volumes"][0]["name"] == "nosize"
    assert pools["default"]["booked"] == 200 * 2**20


def test_inventory_shows_unmanaged_objects(api, registered):
    body = api.get("/api/v1/cluster/inventory", headers=VIEWER).get_json()
    assert [(i["name"], i["managed"]) for i in body["instances"]] == [("gb-like", False)]
    volumes = {v["name"]: v for v in body["volumes"]}
    assert volumes["b-data"]["project"] == "team-b" and not volumes["b-data"]["managed"]


def test_inventory_shows_networks_and_what_joins_them(api, registered):
    """The recorded instance has no NIC of its own: it joins incusbr0 through its profile, so
    the networks come from `expanded_devices`. Host interfaces are not managed networks."""
    body = api.get("/api/v1/cluster/inventory", headers=VIEWER).get_json()
    assert body["instances"][0]["networks"] == ["incusbr0"]
    assert body["networks"] == [{"name": "incusbr0", "type": "bridge", "managed": True,
                                 "ipv4": "10.42.0.1/24"}]


def test_inventory_is_unknown_when_the_networks_cannot_be_read(api, registered, fake):
    del fake.routes[("GET", "/1.0/networks")]
    body = api.get("/api/v1/cluster/inventory", headers=VIEWER).get_json()
    assert body["status"] == "unknown"
    assert body["instances"] is None and body["networks"] is None


# -- growing a pool ---------------------------------------------------------------------------

GROW = "/api/v1/cluster/pools/looppool/members/corral-lab-2/grow"
BACKING = "/api/v1/cluster/pools/looppool/members/corral-lab-2/backing"


def test_a_grow_without_a_known_backing_is_refused(api, registered, fake):
    response = api.post(GROW, json={"size": "7GiB"}, headers=ADMIN)
    assert response.status_code == 409
    assert response.get_json()["title"] == "Backing filesystem unknown"
    assert fake.sent("PATCH") == []


def test_grow_after_recording_the_backing(api, registered, fake):
    assert api.put(BACKING, json={"dir_pool": "dirpool"}, headers=ADMIN).status_code == 200
    fake.routes[("PATCH", "/1.0/storage-pools/looppool")] = "pool_grow"
    response = api.post(GROW, json={"size": "7GiB"}, headers=ADMIN)
    assert response.status_code == 200, response.get_json()
    patch = fake.sent("PATCH")[-1]
    assert json.loads(patch.read()) == {"config": {"size": "7GiB"}}
    assert patch.url.params["target"] == M
    assert patch.headers["If-Match"] == fixture("pool_looppool")["etag"]


@pytest.mark.parametrize("size,status,title", [
    ("5GiB", 422, "A pool never shrinks"),
    ("4GiB", 422, "A pool never shrinks"),
    ("100GiB", 409, "Not enough space on the host"),   # dirpool's filesystem has ~17.9 GB free
])
def test_shrinks_and_oversized_grows_are_refused(api, registered, fake, size, status, title):
    api.put(BACKING, json={"dir_pool": "dirpool"}, headers=ADMIN)
    response = api.post(GROW, json={"size": size}, headers=ADMIN)
    assert (response.status_code, response.get_json()["title"]) == (status, title)
    assert fake.sent("PATCH") == []


def test_only_a_loop_pool_grows(api, registered, fake):
    response = api.post("/api/v1/cluster/pools/dirpool/members/corral-lab-2/grow",
                        json={"size": "50GiB"}, headers=ADMIN)
    assert response.status_code == 409
    assert fake.sent("PATCH") == []


def test_the_backing_must_be_a_dir_pool(api, registered):
    response = api.put(BACKING, json={"dir_pool": "default"}, headers=ADMIN)
    assert response.status_code == 422
