import httpx
import pytest

from domains.cluster.connection import TRANSPORT
from domains.cluster.models import Cluster
from domains.stacks import actions
from infrastructure import probes
from infrastructure.database import db
from infrastructure.queue import INLINE
from shared.encryption import encrypt
from tests.infrastructure.incus.fake import fixture
from tests.infrastructure.incus.simulated import SimulatedIncus

LAB_CERT = fixture("server")["body"]["metadata"]["environment"]["certificate"]

OPERATOR = {"X-Test-As": "ana@HOME.EXAMPLE:operator"}
VIEWER = {"X-Test-As": "eva@HOME.EXAMPLE:viewer"}
ADMIN = {"X-Test-As": "root-free@HOME.EXAMPLE:admin"}

MANIFEST = """\
apiVersion: corral/v1
kind: Stack
metadata: {name: shop, project: default}
spec:
  placement: {member: node01}
  secrets:
    db-password: {generate: {length: 24}}
  volumes:
    pgdata: {size: 2GiB}
  services:
    db:
      image: {oci: docker.io/library/postgres:16}
      resources: {cpu: 1, memory: 512MiB, disk: 4GiB}
      env:
        POSTGRES_PASSWORD: {secret: db-password}
        POSTGRES_DB: shop
      mounts:
        - {volume: pgdata, path: /var/lib/postgresql/data}
      probes:
        ready: {exec: [pg_isready, -U, postgres], timeout: 5s}
    web:
      image: {oci: docker.io/library/nginx:1.27}
      resources: {cpu: 1, memory: 256MiB}
      env:
        DATABASE_URL: "postgres://postgres:${secret:db-password}@${services.db.host}/shop"
      files:
        - path: /etc/app/config.ini
          mode: "0640"
          content: |
            [db]
            url = postgres://postgres:${secret:db-password}@${services.db.host}/shop
            home = $${HOME}
"""


@pytest.fixture
def sim():
    return SimulatedIncus()


@pytest.fixture
def stacks_app(db_app, sim, monkeypatch):
    db_app.extensions[TRANSPORT] = httpx.MockTransport(sim)
    db_app.extensions[INLINE] = True
    monkeypatch.setattr(actions, "PROBE_INTERVAL", 0.01)
    # The simulated member is corral's own host; test_vantage.py covers the others.
    monkeypatch.setattr(probes, "on_this_host", lambda address: True)
    with db_app.app_context():
        db.session.add(Cluster(
            name="home", addresses=["https://192.0.2.10:8443"], server_cert=LAB_CERT,
            client_cert=LAB_CERT, client_key_encrypted=encrypt("unused"),
            domain="home.example", stack_pool="corral", stack_network="incusbr0",
            registered_by="test"))
        db.session.commit()
    yield db_app
    from domains.monitor.events import _KEY as _EVENTS_KEY
    from domains.monitor.sampler import _SAMPLER_KEY
    for key in (_SAMPLER_KEY, _EVENTS_KEY):
        if key in db_app.extensions:
            db_app.extensions[key].stop()


@pytest.fixture
def api(stacks_app):
    return stacks_app.test_client()


@pytest.fixture
def put(api):
    def put(text=MANIFEST, name="shop", headers=OPERATOR, message=None):
        return api.put(f"/api/v1/stacks/{name}", json={"manifest": text, "message": message},
                       headers=headers)
    return put


@pytest.fixture
def plan(api):
    def plan(name="shop", kind="apply", expect=201, **body):
        response = api.post(f"/api/v1/stacks/{name}/plans", json={"kind": kind, **body},
                            headers=OPERATOR)
        assert response.status_code == expect, response.get_json()
        return response.get_json()
    return plan


@pytest.fixture
def apply(api):
    def apply(plan_id, expect=202):
        response = api.post(f"/api/v1/plans/{plan_id}/apply", headers=OPERATOR)
        assert response.status_code == expect, response.get_json()
        return response.get_json()
    return apply
