"""
The ingress and routes against a simulated Incus (PLAN 4.1, 4.2): enabling a member's ingress,
pinned addresses for its proxy devices, route files written, validated, reloaded, checked and
removed, and every refusal on the way.
"""

import json

import pytest

from domains.cluster.models import Cluster
from domains.stacks import service
from infrastructure import probes
from infrastructure.database import db
from tests.domains.stacks.conftest import ADMIN, OPERATOR, VIEWER

pytestmark = pytest.mark.postgres
KEY = "user.corral.stack"
CADDY = "ingress-node01-caddy"
ROUTE = "/etc/caddy/route-hello.home.example.caddyfile"

HELLO = """\
apiVersion: corral/v1
kind: Stack
metadata: {name: hello, project: default}
spec:
  placement: {member: node01}
  services:
    web:
      image: {oci: docker.io/library/nginx:1.27}
      resources: {cpu: 1, memory: 128MiB, disk: 2GiB}
      routes:
        - {host: "hello.${cluster.domain}", port: 80}
      probes:
        ready: {http: {port: 80, path: /, expect: 200}, timeout: 5s}
"""


@pytest.fixture
def put(api):
    def put(text=HELLO, name="hello", headers=OPERATOR):
        return api.put(f"/api/v1/stacks/{name}", json={"manifest": text}, headers=headers)
    return put


@pytest.fixture
def plan(api):
    def plan(name="hello", kind="apply", expect=201):
        response = api.post(f"/api/v1/stacks/{name}/plans", json={"kind": kind},
                            headers=OPERATOR)
        assert response.status_code == expect, response.get_json()
        return response.get_json()
    return plan


@pytest.fixture(autouse=True)
def probes_pass(monkeypatch):
    monkeypatch.setattr(probes, "http", lambda *a, **k: (probes.PASS, "200"))
    calls = []

    def route(*args, **kwargs):
        calls.append(args)
        return probes.PASS, "https://hello.home.example:9443: 200; http redirects to it"
    monkeypatch.setattr(probes, "route", route)
    return calls


def _tls(app, mode="internal"):
    with app.app_context():
        db.session.execute(db.update(Cluster).values(ingress_tls=mode))
        db.session.commit()


@pytest.fixture
def enable(api):
    def enable(member="node01", headers=ADMIN, expect=201):
        response = api.post(f"/api/v1/cluster/members/{member}/ingress", headers=headers)
        assert response.status_code == expect, response.get_json()
        return response.get_json()
    return enable


@pytest.fixture
def ingress(enable, apply, stacks_app):
    _tls(stacks_app)
    operation = apply(enable()["id"])
    assert operation["status"] == "completed", operation
    return operation


# -- the ingress stack ------------------------------------------------------------------------

def test_only_an_admin_enables_an_ingress(enable):
    enable(headers=OPERATOR, expect=403)
    enable(member="node09", expect=404)


def test_the_ingress_plan_pins_caddy_and_publishes_the_ingress_ports(enable, sim):
    sim.static_leases.append("10.42.0.254")        # someone else's reservation
    plan = enable()
    assert plan["stack"] == "ingress-node01"
    create = next(a for a in plan["actions"] if a["action"] == "create-instance")
    devices = create["params"]["devices"]
    assert devices["eth0"]["ipv4.address"] == "10.42.0.253"
    assert devices["https"] == {"type": "proxy", "listen": "tcp:192.0.2.10:9443",
                                "connect": "tcp:10.42.0.253:9443", "nat": "true"}
    assert devices["http"]["listen"] == "tcp:192.0.2.10:9080"
    caddyfile = next(a for a in plan["actions"] if a["action"] == "write-files")
    content = caddyfile["params"]["files"][0]["content"]
    assert "http_port 9080" in content and "https_port 9443" in content
    assert "import /etc/caddy/route-*.caddyfile" in content


def test_an_applied_ingress_keeps_its_pin_and_plans_nothing_more(ingress, enable, plan, sim,
                                                                 stacks_app):
    caddy = sim.instance(CADDY)
    assert caddy["status"] == "Running"
    assert caddy["devices"]["eth0"]["ipv4.address"] == "10.42.0.254"
    assert ("ingress-node01-caddy", ["wget", "-q", "-O", "/dev/null",
                                     "http://127.0.0.1:2019/config/"]) in sim.execs
    with stacks_app.app_context():
        assert service.find_stack("ingress-node01").role == "ingress"
    assert plan(name="ingress-node01")["actions"] == []    # the pin is read back, not re-picked


def test_ingress_names_are_reserved(put):
    text = HELLO.replace("name: hello,", "name: ingress-node01,")
    response = put(text, name="ingress-node01")
    assert response.status_code == 422
    assert "corral makes them" in json.dumps(response.get_json())


def test_the_tls_mode_is_stated_never_inferred(api):
    refused = api.put("/api/v1/cluster/settings", json={"ingress_tls": "caddy"}, headers=ADMIN)
    assert refused.status_code == 422
    stated = api.put("/api/v1/cluster/settings", json={"ingress_tls": "internal"}, headers=ADMIN)
    assert stated.status_code == 200 and stated.get_json()["ingress_tls"] == "internal"
    assert api.put("/api/v1/cluster/settings", json={"ingress_tls": "internal"},
                   headers=OPERATOR).status_code == 403


# -- routes -----------------------------------------------------------------------------------

def test_a_route_needs_the_tls_mode_and_the_ingress(put, plan, stacks_app, enable, apply):
    put(HELLO)
    refused = plan(expect=409)["problems"]
    assert any("TLS mode" in p for p in refused)
    assert any("corral ingress enable node01" in p for p in refused)
    _tls(stacks_app)
    enabled = enable()
    assert any("ingress on node01 is new" in p for p in plan(expect=409)["problems"])
    apply(enabled["id"])
    assert plan()["actions"]


def test_a_route_is_written_validated_reloaded_and_checked(ingress, put, plan, apply, sim,
                                                           stacks_app, probes_pass):
    put(HELLO)
    document = plan()
    assert [(a["action"], a["target"]) for a in document["actions"]][-2:] == [
        ("write-route", CADDY), ("check-route", CADDY)]
    assert document["routes"] == [{"host": "hello.home.example", "service": "web",
                                   "url": "https://hello.home.example:9443"}]
    assert "DNS (manual): hello.home.example → 192.0.2.10, then " \
           "https://hello.home.example:9443" in document["notes"]
    operation = apply(document["id"])
    assert operation["status"] == "completed", operation

    stack_id = service_id(stacks_app, "hello")
    content = sim.files[("default", CADDY, ROUTE)]["content"].decode()
    assert content.startswith(f"# corral stack {stack_id} (hello)")
    assert "https://hello.home.example:9443 {\n\ttls internal\n\treverse_proxy " \
           "hello-web.incus:80\n}" in content
    assert "http://hello.home.example:9080 {\n\tredir https://hello.home.example:9443{uri} 308" \
        in content
    commands = [command for name, command in sim.execs if name == CADDY]
    assert commands[-2][:2] == ["caddy", "validate"] and commands[-1][:2] == ["caddy", "reload"]
    assert probes_pass[-1] == ("192.0.2.10", 9443, 9080, "hello.home.example")
    assert plan()["actions"] == []          # the file is read back and matches
    listed = next(s for s in api_list(stacks_app) if s["name"] == "hello")
    assert [(s["name"], [r["host"] for r in s["routes"]]) for s in listed["services"]] == [
        ("web", ["hello.home.example"])]


def test_a_route_caddy_refuses_is_taken_back_out(ingress, put, plan, apply, sim):
    def refuse(name, command):
        if command[:2] == ["caddy", "validate"]:
            return 1, "Error: adapting config using caddyfile: unrecognized directive"
        return None
    sim.exec_rules = refuse
    put(HELLO)
    operation = apply(plan()["id"])
    step = next(s for s in operation["steps"] if s["action"] == "write-route")
    assert step["status"] == "failed"
    assert "unrecognized directive" in step["detail"] and "taken back out" in step["detail"]
    assert ("default", CADDY, ROUTE) not in sim.files
    assert not any(c[:2] == ["caddy", "reload"] for n, c in sim.execs if n == CADDY)


def test_a_route_that_does_not_answer_fails_the_step(ingress, put, plan, apply, monkeypatch):
    monkeypatch.setattr(probes, "route", lambda *a, **k: (probes.FAIL, "502 from the ingress"))
    monkeypatch.setattr("domains.ingress.plan.CHECK_TIMEOUT", 1)
    put(HELLO)
    operation = apply(plan()["id"])
    step = next(s for s in operation["steps"] if s["action"] == "check-route")
    assert step["status"] == "failed" and "502" in step["detail"]


def test_a_host_another_stack_routes_is_refused(ingress, put, plan):
    assert put(HELLO).status_code == 201
    other = HELLO.replace("name: hello,", "name: hola,")
    assert put(other, name="hola").status_code == 201
    assert any("routed by stack hello" in p for p in plan(name="hola", expect=409)["problems"])


def test_a_route_file_written_by_hand_is_never_overwritten(ingress, put, plan, sim):
    sim.files[("default", CADDY, ROUTE)] = {"content": b"hello.home.example { respond hi }\n",
                                            "mode": "0644", "uid": "0", "gid": "0"}
    put(HELLO)
    assert any("belongs to nobody (written by hand)" in p
               for p in plan(expect=409)["problems"])


def test_deleting_a_stack_removes_its_route_first(ingress, put, plan, apply, sim):
    put(HELLO)
    apply(plan()["id"])
    document = plan(kind="delete")
    assert document["actions"][0]["action"] == "remove-route"
    operation = apply(document["id"])
    assert operation["status"] == "completed", operation
    assert ("default", CADDY, ROUTE) not in sim.files
    assert sim.execs[-1] == (CADDY, ["caddy", "reload", "--config", "/etc/caddy/Caddyfile",
                                     "--adapter", "caddyfile"])


def test_the_ingress_is_not_deleted_while_it_serves_routes(ingress, put, plan, apply):
    put(HELLO)
    apply(plan()["id"])
    refused = plan(name="ingress-node01", kind="delete", expect=409)
    assert any("hello.home.example" in p for p in refused["problems"])
    apply(plan(kind="delete")["id"])
    assert plan(name="ingress-node01", kind="delete")["actions"]


def test_a_route_step_refuses_a_file_another_stack_owns(ingress, put, plan, apply, sim,
                                                        stacks_app):
    put(HELLO)
    apply(plan()["id"])
    stranger = "22222222-2222-4222-8222-222222222222"
    sim.files[("default", CADDY, ROUTE)]["content"] = (
        f"# corral stack {stranger} (other)\nhello.home.example {{}}\n").encode()
    document = plan(kind="delete")      # the file is no longer the stack's: nothing to remove
    assert all(a["action"] != "remove-route" for a in document["actions"])
    from domains.cluster.connection import incus_for, registered_cluster
    from domains.operations.dispatcher import StepContext
    from domains.operations.models import Operation, OperationStep
    from domains.stacks import actions
    from infrastructure.incus import OwnershipError
    with stacks_app.app_context():
        ingress_stack = service.find_stack("ingress-node01")
        operation = db.session.execute(db.select(Operation)).scalars().first()
        step = OperationStep(operation_id=operation.id, position=99, action="remove-route",
                             target=CADDY, summary="t", timeout_seconds=10,
                             params={"project": "default", "member": "node01", "name": CADDY,
                                     "ingress_stack": ingress_stack.id,
                                     "host": "hello.home.example", "path": ROUTE})
        db.session.add(step)
        db.session.commit()
        with incus_for(registered_cluster()) as incus:
            context = StepContext(step, incus, {"stack": service.find_stack("hello").id,
                                                "revision": 1, "secrets": dict}, None)
            with pytest.raises(OwnershipError, match=f"belongs to stack {stranger}"):
                actions.remove_route(context)
    assert ("default", CADDY, ROUTE) in sim.files


def test_the_stack_page_shows_its_routes(ingress, put, api):
    put(HELLO)
    shown = api.get("/api/v1/stacks/hello", headers=VIEWER).get_json()
    assert shown["routes"] == [{"service": "web", "host": "hello.home.example", "port": 80,
                                "url": "https://hello.home.example:9443", "display": None}]
    assert shown["role"] is None


def test_the_ingress_ca_root_can_be_downloaded(ingress, api, sim):
    missing = api.get("/api/v1/cluster/members/node01/ingress/ca.crt", headers=VIEWER)
    assert missing.status_code == 404 and missing.get_json()["title"] == "No CA yet"
    pem = b"-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n"
    sim.files[("default", CADDY, "/data/caddy/pki/authorities/local/root.crt")] = {
        "content": pem, "mode": "0644", "uid": "0", "gid": "0"}
    response = api.get("/api/v1/cluster/members/node01/ingress/ca.crt", headers=VIEWER)
    assert response.status_code == 200 and response.data == pem
    assert "corral-ingress-node01.crt" in response.headers["Content-Disposition"]
    assert api.get("/api/v1/cluster/members/node09/ingress/ca.crt",
                   headers=VIEWER).status_code == 404


def service_id(app, name):
    with app.app_context():
        return service.find_stack(name).id


def api_list(stacks_app):
    """The stack list as the cluster map reads it."""
    response = stacks_app.test_client().get("/api/v1/stacks",
                                            headers={"X-Test-As": "eva@HOME.EXAMPLE:viewer"})
    return response.get_json()["stacks"]


# -- displays (ADR 0018) ------------------------------------------------------------------------

def test_a_display_route_is_offered_on_its_instances_screen_menu(ingress, put, plan, apply, api):
    put(HELLO.replace('port: 80}', 'port: 80, websocket: true, display: kasmvnc}'))
    assert apply(plan()["id"])["status"] == "completed"
    shown = api.get("/api/v1/instances/default/hello-web", headers=VIEWER).get_json()
    assert shown["displays"] == [{"protocol": "kasmvnc", "host": "hello.home.example",
                                  "url": "https://hello.home.example:9443"}]


def test_a_route_without_a_display_is_not_a_screen(ingress, put, plan, apply, api):
    put()
    assert apply(plan()["id"])["status"] == "completed"
    shown = api.get("/api/v1/instances/default/hello-web", headers=VIEWER).get_json()
    assert shown["displays"] == []


def test_an_unknown_display_protocol_is_refused(put):
    response = put(HELLO.replace('port: 80}', 'port: 80, display: rdp}'))
    assert response.status_code == 422


# -- GPU sensors, read through the ingress (ADR 0018, "As built: GPU sensors") ---------------

A770 = "/sys/bus/pci/devices/0000:2b:00.0"
SENSORS = {
    f"{A770}/hwmon/hwmon3/temp1_input": b"58000\n",
    f"{A770}/hwmon/hwmon3/energy1_input": b"1000000000\n",
    f"{A770}/hwmon/hwmon3/power1_max": b"190000000\n",
    f"{A770}/drm/card0/gt_act_freq_mhz": b"1200\n",
    f"{A770}/drm/card0/gt_max_freq_mhz": b"2400\n",
}
GPU = {"pci_address": "0000:2b:00.0", "vendor": "Intel Corporation", "product": "DG2 [Arc A770]",
       "driver": "i915", "drm": {"card_name": "card0", "render_name": "renderD128"}}


def _sensors(sim, files=SENSORS):
    for path, content in files.items():
        sim.files[("default", CADDY, path)] = {"content": content, "mode": None, "uid": None,
                                               "gid": None}


def test_gpu_sensors_are_read_through_the_ingress_and_power_is_the_energy_rate(ingress, sim,
                                                                               stacks_app):
    from domains.monitor import sampler as sampling
    sim.gpus = [GPU]
    _sensors(sim)
    clock = iter([100.0, 102.0])
    monitor = sampling.Sampler(stacks_app, clock=lambda: next(clock))
    start = len(sim.requests)
    with stacks_app.app_context():
        first = monitor.sample()["members"]["node01"]["gpus"][0]
        _sensors(sim, {f"{A770}/hwmon/hwmon3/energy1_input": b"1050000000\n"})
        second = monitor.sample()["members"]["node01"]["gpus"][0]
    assert first["status"] == "ok" and first["power"] is None          # one reading: no rate
    assert second["power"] == pytest.approx(25.0)                       # 50 J in 2 s
    assert second["temperature"] == 58.0 and second["power_max"] == 190.0
    assert second["frequency"] == 1200.0 and second["frequency_max"] == 2400.0
    assert second["busy"] is None and second["vram_used"] is None       # i915: unknown
    reads = [r for r in sim.requests[start:] if r.url.path.endswith("/files")]
    assert {r.url.path for r in reads} == {f"/1.0/instances/{CADDY}/files"}
    assert all(r.method == "GET" for r in reads)


def test_gpu_sensors_are_unknown_without_a_running_ingress(ingress, sim, stacks_app):
    from domains.monitor import sampler as sampling
    sim.gpus = [GPU]
    _sensors(sim)
    sim.instance(CADDY)["status"] = "Stopped"
    with stacks_app.app_context():
        gpu = sampling.Sampler(stacks_app).sample()["members"]["node01"]["gpus"][0]
    assert gpu["status"] == "unknown" and "not running" in gpu["reason"]
    assert gpu["temperature"] is None


def test_gpu_sensors_are_unknown_without_an_ingress(sim, stacks_app):
    from domains.monitor import sampler as sampling
    sim.gpus = [GPU]
    with stacks_app.app_context():
        gpu = sampling.Sampler(stacks_app).sample()["members"]["node01"]["gpus"][0]
    assert gpu["status"] == "unknown" and "no ingress" in gpu["reason"]


def test_a_gpu_whose_driver_publishes_nothing_says_so(ingress, sim, stacks_app):
    from domains.monitor import sampler as sampling
    sim.gpus = [{**GPU, "driver": "vfio-pci"}]
    with stacks_app.app_context():
        gpu = sampling.Sampler(stacks_app).sample()["members"]["node01"]["gpus"][0]
    assert gpu["status"] == "unknown" and "vfio-pci" in gpu["reason"]
