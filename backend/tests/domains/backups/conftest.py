"""The backup tests' stack, target and server: a simulated Incus, a real FTP server and the
real restic (ADR 0020)."""

import os

import pytest

from tests.domains.stacks.conftest import (  # noqa: F401
    ADMIN,
    MANIFEST,
    OPERATOR,
    api,
    apply,
    plan,
    put,
    sim,
    stacks_app,
)
from tests.infrastructure.targets import servers

MARKED = MANIFEST.replace("pgdata: {size: 2GiB}", "pgdata: {size: 2GiB, backup: true}")
DATA = os.urandom(200_000)
URL = "/api/v1/stacks/shop/backups"
GiB = 2**30


@pytest.fixture
def server(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    running = servers.Ftp(root)
    running.root = root
    yield running
    running.stop()


@pytest.fixture
def target(api, server):  # noqa: F811
    def target(name="nas", encrypted=True, key=True):
        made = api.post("/api/v1/backups/targets", headers=ADMIN, json={
            "name": name, "kind": "ftp", "prefix": name, "encrypted": encrypted,
            "settings": server.settings()})
        assert made.status_code == 201, made.text
        if key:
            api.post("/api/v1/backups/recovery-key", headers=ADMIN)
    return target


@pytest.fixture
def shop(put, plan, apply, sim):  # noqa: F811
    """The stack, applied, with something in its volume. Returns the volume."""
    assert put(MARKED).status_code in (200, 201)
    apply(plan()["id"])
    (volume,) = sim.volumes.values()
    volume["data"] = DATA
    return volume


@pytest.fixture
def take(api):  # noqa: F811
    def take(expect=202, target="nas"):
        response = api.post(URL, json={"target": target}, headers=OPERATOR)
        assert response.status_code == expect, response.text
        return response.get_json()
    return take
