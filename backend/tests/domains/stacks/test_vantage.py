"""
Where a ready probe runs, and what counts as proof. A stack on another member is asked from that
member's ingress, never from corral's host, whose bridge may hold another instance at the same
address. A check that never passed is planned again.
"""

import socket
import threading
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from domains.cluster.models import Cluster
from domains.stacks import vantage
from infrastructure import probes
from infrastructure.database import db
from infrastructure.incus import IncusError, Outcome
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


# -- every place a probe runs from says the same of the same service ------------------------------

class FromHost:
    """A real server on this host."""

    def __init__(self, monkeypatch):
        self.server = None

    def where(self, does):
        listener = socket.create_server(("127.0.0.1", 0))
        address = listener.getsockname()
        if does == "refuses":
            listener.close()
            return vantage.CorralHost(), *address
        self.server = listener

        def serve():
            try:
                while True:
                    connection, _ = listener.accept()
                    with connection:
                        connection.recv(4096)
                        if isinstance(does, bytes):
                            connection.sendall(does)
            except OSError:
                pass
        threading.Thread(target=serve, daemon=True).start()
        return vantage.CorralHost(), *address

    def close(self):
        if self.server:
            self.server.close()


class FromIngress:
    """BusyBox's answers (lab)."""

    def __init__(self, monkeypatch):
        pass

    def where(self, does):
        said = {"refuses": (1, "can't connect to remote host (10.42.0.5): Connection refused"),
                b"": (1, "wget: error getting response")}.get(does)
        if said is None:
            line = does.splitlines()[0].decode()
            said = (0 if " 200 " in line else 1, f"  {line}\n")
        ctx = context(Incus(exec_says=said))
        return vantage.of(ctx({"project": "default", "member": "node02", "name": CADDY,
                               "ingress_stack": "s"})), "10.42.0.5", 80

    def close(self):
        pass


class ThroughIncus:
    def __init__(self, monkeypatch):
        pass

    def where(self, does):
        ctx = context(Incus(port=does))
        return vantage.of(ctx(vantage.PORT_FORWARD)), "10.42.0.5", 80

    def close(self):
        pass


class Incus:
    """What a vantage asks of the client."""

    def __init__(self, exec_says=None, port=None, status="Running"):
        self.exec_says, self.port, self.status, self.owners = exec_says, port, status, []

    def scope(self, project, target=None):
        return (project, target)

    def exec(self, scope, owner, name, command):
        # `nc -z` says that it connected with its exit code alone.
        code, said = self.exec_says
        return (0 if command[0] == "nc" and "refused" not in said else code), said

    def exec_log(self, scope, log, limit=None):
        return log

    def find_instance(self, scope, name):
        return SimpleNamespace(data={"status": self.status})

    @contextmanager
    def port_forward(self, scope, owner, name, address, port):
        self.owners.append(owner)
        if self.port == "refuses":
            raise IncusError(500, f"dial tcp {address}:{port}: connect: connection refused",
                             "POST", "p")
        if isinstance(self.port, Exception):
            raise self.port
        said = [self.port, b""]
        yield SimpleNamespace(send=lambda data, timeout: None,
                              receive=lambda limit, timeout: said.pop(0))


def context(incus):
    def wait(operation, timeout=None):
        code, said = operation
        return SimpleNamespace(outcome=Outcome.SUCCESS, error="",
                               metadata={"return": code, "output": {"2": said}})

    def of(via):
        return SimpleNamespace(
            incus=incus, wait=wait, remaining=lambda: 30.0,
            extras={"stack": "copy", "revision": 1, "copy_of": "original"},
            step=SimpleNamespace(params={"project": "default", "member": "node02", "name": "box",
                                         "via": via}))
    return of


OK = b"HTTP/1.1 200 OK\r\nServer: x\r\n\r\n"


@pytest.mark.parametrize("does, tcp, http", [
    (OK, probes.PASS, probes.PASS),
    (b"HTTP/1.1 404 Not Found\r\n\r\n", probes.PASS, probes.FAIL),
    (b"HTTP/1.1 302 Found\r\nLocation: /\r\n\r\n", probes.PASS, probes.FAIL),
    (b"", probes.PASS, probes.FAIL),
    ("refuses", probes.FAIL, probes.FAIL)])
@pytest.mark.parametrize("place", [FromHost, FromIngress, ThroughIncus])
def test_every_place_says_the_same_of_the_same_service(monkeypatch, place, does, tcp, http):
    here = place(monkeypatch)
    try:
        view, address, port = here.where(does)
        assert view.tcp(address, port)[0] == tcp
        assert view.http(address, port, "/up", 200)[0] == http
    finally:
        here.close()


@pytest.mark.parametrize("incus", [
    Incus(port="refuses", status="Stopped"),
    Incus(port=IncusError(500, "Instance is not running", "POST", "p")),
    Incus(port=IncusError(500, "connect: no route to host", "POST", "p")),
    Incus(port=IncusError(404, "Instance not found", "POST", "p"))])
def test_a_port_incus_could_not_open_says_nothing_of_the_service(incus):
    view = vantage.of(context(incus)(vantage.PORT_FORWARD))
    assert view.tcp("10.42.0.5", 80)[0] == view.http("10.42.0.5", 80, "/", 200)[0] == probes.UNKNOWN
    assert not incus.owners or incus.owners[0].copy_of == "original"


@pytest.mark.parametrize("error", [TimeoutError(), ConnectionError("ReadError")])
def test_a_port_that_takes_the_question_and_never_answers_fails(error):
    view = vantage.of(context(Incus(port=error))(vantage.PORT_FORWARD))
    assert view.http("10.42.0.5", 80, "/", 200)[0] == probes.FAIL


def test_a_vms_address_is_found_by_its_card_and_not_by_its_name(put, plan, apply, sim,
                                                               monkeypatch):
    """The guest of a VM calls `eth0` as it likes (`enp5s0` in the lab)."""
    asked = []
    monkeypatch.setattr(probes, "tcp", lambda address, port, *a: (
        asked.append(address), (probes.PASS, "open"))[1])
    sim.nic_names["site-web"] = "enp5s0"
    assert put(SITE % TCP, name="site").status_code == 201
    assert apply(plan("site")["id"])["status"] == "completed"
    assert asked and asked[0].startswith("10.")
