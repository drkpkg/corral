"""
Where a ready probe runs, and what counts as proof. A stack on another member is asked from that
member's ingress, never from corral's host, whose bridge may hold another instance at the same
address. A check that never passed is planned again.
"""

import pytest

from domains.cluster.models import Cluster
from infrastructure import probes
from infrastructure.database import db
from tests.domains.stacks.conftest import ADMIN

pytestmark = pytest.mark.postgres
CADDY = "ingress-node01-caddy"
is_local = probes.on_this_host          # the real one, taken before the fixture replaces it

SITE = """\
apiVersion: corral/v1
kind: Stack
metadata: {name: site, project: default}
spec:
  placement: {member: node01}
  services:
    web:
      image: {oci: docker.io/library/nginx:1.27}
      resources: {cpu: 1, memory: 128MiB, disk: 2GiB}
      probes:
        ready: {%s, timeout: 1s}
"""
HTTP = "http: {port: 80, path: /up, expect: 200}"
TCP = "tcp: {port: 5432}"
EXEC = "exec: ['true']"


@pytest.fixture
def remote(stacks_app, monkeypatch):
    """The member is not corral's host. Asking from there reaches a decoy that says yes."""
    monkeypatch.setattr(probes, "on_this_host", lambda address: False)
    monkeypatch.setattr(probes, "http", lambda *a, **k: (probes.PASS, "the decoy said 200"))
    monkeypatch.setattr(probes, "tcp", lambda *a, **k: (probes.PASS, "the decoy accepted"))


@pytest.fixture
def ingress(api, apply):
    response = api.post("/api/v1/cluster/members/node01/ingress", headers=ADMIN)
    assert apply(response.get_json()["id"])["status"] == "completed"


@pytest.fixture
def deploy(put, plan, apply):
    def deploy(probe):
        assert put(SITE % probe, name="site").status_code in (200, 201)
        return apply(plan("site")["id"])
    return deploy


def _status(api):
    return api.get("/api/v1/stacks/site", headers=ADMIN).get_json()["status"]


def _probe(operation):
    return next(s for s in operation["steps"] if s["action"] == "probe-ready")


def _actions(document):
    return [a["action"] for a in document["actions"]]


@pytest.mark.parametrize("probe, code, said, status", [
    (HTTP, 0, "  HTTP/1.1 200 OK\n  Server: nginx\n", "succeeded"),
    (HTTP, 1, "  HTTP/1.1 404 Not Found\nwget: server returned error", "failed"),
    # wget follows a redirect; the probe's answer is the first one.
    (HTTP, 0, "  HTTP/1.1 302 Found\n  HTTP/1.1 200 OK\n", "failed"),
    (HTTP, 1, "wget: can't connect to remote host (10.42.0.5): Connection refused", "failed"),
    (HTTP, 1, "wget: can't connect to remote host (10.42.0.5): Host is unreachable", "unknown"),
    (TCP, 0, "10.42.0.5 (10.42.0.5:5432) open", "succeeded"),
    (TCP, 1, "", "failed"),
    (TCP, 1, "nc: 10.42.0.5 (10.42.0.5:5432): Host is unreachable", "unknown"),
])
def test_another_members_stack_is_asked_from_its_ingress(remote, ingress, deploy, sim, probe,
                                                         code, said, status):
    sim.exec_rules = lambda name, command: (code, said) if name == CADDY else None
    step = _probe(deploy(probe))
    assert step["status"] == status, step
    assert CADDY in step["detail"] and "decoy" not in step["detail"]


@pytest.mark.parametrize("probe", [HTTP, TCP])
def test_without_that_ingress_the_plan_is_refused(remote, put, plan, probe):
    put(SITE % probe, name="site")
    problems = plan("site", expect=409)["problems"]
    assert any("corral ingress enable node01" in p for p in problems), problems


def test_an_exec_probe_needs_no_ingress(remote, deploy):
    assert deploy(EXEC)["status"] == "completed"


def test_corrals_own_member_is_asked_from_the_host(deploy, monkeypatch, sim):
    monkeypatch.setattr(probes, "http", lambda *a, **k: (probes.PASS, "asked from the host"))
    step = _probe(deploy(HTTP))
    assert (step["status"], "asked from the host" in step["detail"]) == ("succeeded", True)


@pytest.mark.parametrize("result", [probes.FAIL, probes.UNKNOWN])
def test_a_check_that_did_not_pass_is_planned_again(api, deploy, plan, apply, monkeypatch, result):
    monkeypatch.setattr(probes, "http", lambda *a, **k: (result, "404"))
    assert deploy(HTTP)["status"] != "completed"
    again = plan("site")
    assert _actions(again) == ["probe-ready"]           # everything else is in place
    assert apply(again["id"])["status"] != "completed"
    assert _status(api) != "active"

    monkeypatch.setattr(probes, "http", lambda *a, **k: (probes.PASS, "200"))
    assert apply(plan("site")["id"])["status"] == "completed"
    assert _status(api) == "active"
    assert _actions(plan("site")) == []                 # proven once is enough


def test_a_route_whose_check_failed_is_checked_again(ingress, put, plan, apply, stacks_app,
                                                     monkeypatch):
    with stacks_app.app_context():
        db.session.execute(db.update(Cluster).values(ingress_tls="internal"))
        db.session.commit()
    text = (SITE % EXEC).replace("      probes:", "      routes:\n"
                                 "        - {host: site.home.example, port: 80}\n      probes:")
    monkeypatch.setattr(probes, "route", lambda *a, **k: (probes.FAIL, "502"))
    monkeypatch.setattr("domains.ingress.plan.CHECK_TIMEOUT", 1)
    put(text, name="site")
    assert apply(plan("site")["id"])["status"] == "failed"
    assert _actions(plan("site")) == ["check-route"]
    monkeypatch.setattr(probes, "route", lambda *a, **k: (probes.PASS, "200"))
    assert apply(plan("site")["id"])["status"] == "completed"
    assert _actions(plan("site")) == []


def test_only_a_local_address_is_this_host():
    assert is_local("127.0.0.1")
    assert not is_local("192.0.2.10")        # TEST-NET-1, never assigned
