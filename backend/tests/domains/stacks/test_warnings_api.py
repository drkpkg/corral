"""
Incus's own warnings through the panel's API, against a simulated Incus: what is listed and in
which order, acknowledging, roles, and unknown when Incus cannot be read.
"""

import pytest

from tests.domains.stacks.conftest import OPERATOR, VIEWER

pytestmark = pytest.mark.postgres
BASE = "/api/v1/cluster/warnings"
U1, U2, U3 = ("0ca7e7de-97a3-4565-8301-9eb4ea48d5b4", "66d8640f-56d3-46ff-8900-4793986957c6",
              "9a952c32-68b4-4c49-a5d0-d769812440f2")


def warning(uuid, severity="low", status="new", entity="/1.0/instances/edge", seen="T1"):
    """In the shape gb answered (2026-10-13)."""
    return {"uuid": uuid, "type": "Proxy bridge netfilter not enabled", "severity": severity,
            "status": status, "entity_url": entity, "project": "default", "location": "node01",
            "count": 2, "last_message": "br_netfilter kernel module not loaded",
            "first_seen_at": seen, "last_seen_at": seen}


@pytest.fixture
def seen(sim):
    sim.warnings = [warning(U1, seen="2026-10-04T00:46:29Z"),
                    warning(U2, severity="high", entity="/1.0/networks/incusbr0",
                            seen="2026-10-01"),
                    warning(U3, status="resolved")]
    return sim.warnings


def test_unresolved_warnings_worst_first(api, seen):
    body = api.get(BASE, headers=VIEWER).get_json()
    assert body["status"] == "ok"
    assert [w["uuid"] for w in body["warnings"]] == [U2, U1]
    assert body["warnings"][1]["entity"] == {"kind": "instance", "name": "edge",
                                             "project": "default"}
    assert body["warnings"][0]["entity"]["kind"] == "network"


def test_an_operator_acknowledges(api, seen):
    assert api.post(f"{BASE}/{U1}/acknowledge", headers=VIEWER).status_code == 403
    response = api.post(f"{BASE}/{U1}/acknowledge", headers=OPERATOR)
    assert response.status_code == 200
    assert seen[0]["status"] == "acknowledged"
    assert {w["uuid"]: w["status"] for w in response.get_json()["warnings"]}[U1] == "acknowledged"
    assert api.post(f"{BASE}/{U3[:-1]}0/acknowledge", headers=OPERATOR).status_code == 404
    assert api.post(f"{BASE}/not-a-uuid/acknowledge", headers=OPERATOR).status_code == 404


def test_unknown_when_incus_cannot_be_read(api, sim):
    sim.warnings_error = "database is locked"
    body = api.get(BASE, headers=VIEWER).get_json()
    assert body["status"] == "unknown" and body["warnings"] == []
    assert "database is locked" in body["reason"]
