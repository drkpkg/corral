import base64
import hashlib
import json
import pathlib
import re
import shlex

import httpx
import pytest

from domains.cluster import joining
from domains.cluster.connection import TRANSPORT
from domains.cluster.models import Cluster
from infrastructure.database import db
from tests.domains.cluster.test_cluster_api import ADMIN, REGISTRATION, VIEWER
from tests.infrastructure.incus.fake import FakeIncus, fixture

pytestmark = pytest.mark.postgres

RUNNING = "6bc0236a-2858-431e-a581-f16ae4181834"
POOL_CORRAL = {"http_status": 200, "etag": None, "body": {
    "type": "sync", "status": "Success", "status_code": 200, "metadata": {
        "name": "corral", "driver": "btrfs",
        "config": {"size": "16GiB", "source": "/var/lib/incus/disks/corral.img"}}}}
ROUTES = {
    ("GET", "/1.0/cluster"): "cluster",
    ("GET", "/1.0/cluster/members/corral-lab-1"): "server",
    ("GET", "/1.0/storage-pools/corral"): POOL_CORRAL,
    ("GET", "/1.0/operations"): "operations_tokens",
    ("POST", "/1.0/cluster/members"): "join_token_create",
    ("DELETE", f"/1.0/operations/{RUNNING}"): "join_token_revoke",
}
JOIN = {"name": "corral-lab-3", "address": "10.42.0.182", "member_config": [
    {"entity": "storage-pool", "name": "corral", "key": "size", "value": "12GiB"},
    {"entity": "storage-pool", "name": "corral", "key": "source", "value": ""}]}


@pytest.fixture
def fake(db_app):
    fake = FakeIncus(ROUTES)
    db_app.extensions[TRANSPORT] = httpx.MockTransport(fake)
    return fake


@pytest.fixture
def api(db_app, fake):
    client = db_app.test_client()
    assert client.post("/api/v1/cluster", json=REGISTRATION, headers=ADMIN).status_code == 201
    return client


@pytest.mark.parametrize("method,path", [
    ("get", "/api/v1/cluster/join"), ("post", "/api/v1/cluster/join"),
    ("delete", "/api/v1/cluster/join/corral-lab-2"),
])
def test_joining_needs_a_principal(api, method, path):
    assert getattr(api, method)(path, json={}).status_code == 401


def test_a_viewer_cannot_add_a_member(api, fake):
    assert api.post("/api/v1/cluster/join", json=JOIN, headers=VIEWER).status_code == 403
    assert not [r for r in fake.sent("POST") if r.url.path == "/1.0/cluster/members"]


def test_the_form_asks_for_the_member_keys_and_shows_pending_joins(api):
    body = api.get("/api/v1/cluster/join", headers=VIEWER).get_json()
    assert body["incus_version"] == "7.5.1"
    keys = {k["key"]: k["default"] for k in body["member_config"]}
    # size carries over from the answering member; a source is a path on that host, never.
    assert keys == {"size": "16GiB", "source": ""}
    assert [p["name"] for p in body["pending"]] == ["corral-lab-2"]
    assert "secret" not in json.dumps(body)


def test_adding_a_member_returns_the_token_once_and_a_checked_command(api, fake):
    response = api.post("/api/v1/cluster/join", json=JOIN, headers=ADMIN)
    assert response.status_code == 201, response.get_json()
    assert response.headers["Cache-Control"] == "no-store"
    body = response.get_json()
    assert json.loads(base64.b64decode(body["token"]))["server_name"] == "corral-lab-2"
    argv = shlex.split(body["command"])
    assert argv[:4] == ["curl", "--proto", "=https", "-fsSLk"]
    assert argv[4].endswith("/api/v1/cluster/join.sh")
    assert f"{joining.SCRIPT_SHA256}  corral-join.sh" in argv
    assert argv[argv.index("sudo"):] == [
        "sudo", "sh", "corral-join.sh", "--name", "corral-lab-3", "--address", "10.42.0.182",
        "--incus", "7.5.1", "--set", "storage-pool/corral/size=12GiB"]   # empty source left out
    assert body["token"] not in body["command"]


@pytest.mark.parametrize("change,title", [
    ({"name": "bad_name"}, "Invalid member name"),
    ({"name": "-lead"}, "Invalid member name"),
    ({"address": "lab-3.example"}, "Invalid address"),
    ({"member_config": [{"entity": "storage-pool", "name": "other", "key": "size",
                         "value": "1GiB"}]}, "Unknown member key"),
    ({"member_config": [{"entity": "storage-pool", "name": "corral", "key": "size",
                         "value": '1GiB"\nx: y'}]}, "Invalid value"),
])
def test_a_bad_join_is_refused_before_any_token_exists(api, fake, change, title):
    response = api.post("/api/v1/cluster/join", json={**JOIN, **change}, headers=ADMIN)
    assert (response.status_code, response.get_json()["title"]) == (422, title)
    assert not [r for r in fake.sent("POST") if r.url.path == "/1.0/cluster/members"]


def test_an_existing_member_gets_no_token(api, fake):
    # Incus answers 500 for this (join_token_existing_member); corral says it first.
    response = api.post("/api/v1/cluster/join", json={**JOIN, "name": "corral-lab-2"},
                        headers=ADMIN)
    assert response.status_code == 409
    assert not [r for r in fake.sent("POST") if r.url.path == "/1.0/cluster/members"]


def test_revoking_a_pending_join(api, fake):
    assert api.delete("/api/v1/cluster/join/nobody", headers=ADMIN).status_code == 404
    assert fake.sent("DELETE") == []
    assert api.delete("/api/v1/cluster/join/corral-lab-2", headers=ADMIN).status_code == 204
    assert [r.url.path for r in fake.sent("DELETE")] == [f"/1.0/operations/{RUNNING}"]


def test_the_script_is_public_and_is_what_the_command_checks(api):
    response = api.get("/api/v1/cluster/join.sh")
    assert response.status_code == 200
    assert hashlib.sha256(response.data).hexdigest() == joining.SCRIPT_SHA256


def test_a_member_that_joined_becomes_an_address(api, fake, db_app):
    members = fixture("cluster_members")
    members["body"]["metadata"].append({**members["body"]["metadata"][0],
                                        "server_name": "corral-lab-3",
                                        "url": "https://10.42.0.182:8443"})
    fake.routes[("GET", "/1.0/cluster/members")] = members
    api.get("/api/v1/cluster/members", headers=VIEWER)
    with db_app.app_context():
        cluster = db.session.execute(db.select(Cluster)).scalar_one()
        assert cluster.addresses[-1] == "https://10.42.0.182:8443"
        assert len(cluster.addresses) == len(set(cluster.addresses))


def test_the_script_checks_the_same_zabbly_key_as_setup():
    root = pathlib.Path(__file__).resolve().parents[4]
    setup = (root / "setup/corral_setup/context.py").read_text()
    pinned = re.search(r'ZABBLY_KEY_FINGERPRINT = "(\w+)"', setup).group(1)
    assert f"ZABBLY_KEY_FINGERPRINT={pinned}\n" in joining.SCRIPT.decode()
