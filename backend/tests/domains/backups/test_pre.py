"""`spec.backups.pre`, the commands that run before a backup's volumes are frozen (ADR 0020). The
backups are kept in memory."""

import json
from types import SimpleNamespace

import httpx
import pytest

from domains.backups import pre
from domains.operations.dispatcher import StepContext
from domains.operations.models import Operation
from domains.stacks import service as stacks
from infrastructure.database import db
from infrastructure.incus import OperationResult, Outcome
from tests.domains.backups.conftest import NIGHTLY, URL
from tests.domains.stacks.conftest import OPERATOR, VIEWER

pytestmark = pytest.mark.postgres
DUMP = ["sh", "-c", "pg_dump shop > /var/lib/postgresql/data/dump.sql"]
COMMANDS = NIGHTLY.replace("target: nas}", "target: nas, pre: [{service: web, exec: [sync]}, "
                           f"{{service: db, exec: {json.dumps(DUMP)}, timeout: 5m}}]}}")


@pytest.fixture
def prepared(nightly, put, plan, apply):
    """`shop` with a command in each of its services, and nobody's backup yet."""
    assert put(COMMANDS).status_code == 201
    assert apply(plan()["id"])["status"] == "completed"


def back_up(api):
    """Taken by hand and on the manifest's target. The backup, and its first operation."""
    made = api.post(URL, json={}, headers=OPERATOR)
    assert made.status_code == 202, made.text
    (backup,) = api.get(URL, headers=VIEWER).get_json()["backups"]
    with api.application.app_context():
        first = db.session.execute(
            db.select(Operation.id).filter_by(kind="backup")).scalar_one()
    return backup, api.get(f"/api/v1/operations/{first}", headers=VIEWER).get_json()


def frozen(sim):
    """What a backup makes in Incus: the snapshots and the copies of the stack's volumes."""
    return len(sim.volumes) - 1 + sum(len(v.get("snapshots", {})) for v in sim.volumes.values())


def test_the_commands_run_in_order_before_anything_is_frozen(api, prepared, sim):
    before, probed = [], dict(sim.logs)
    sim.exec_rules = lambda name, command: before.append(frozen(sim))
    backup, operation = back_up(api)
    assert backup["status"] == "stored" and backup["error"] is None
    assert sim.execs[-2:] == [
        ("shop-web", ["timeout", "-k", "10", "600", "sync"]),
        ("shop-db", ["timeout", "-k", "10", "300", *DUMP])]
    assert before[-2:] == [0, 0]
    assert [s["action"] for s in operation["steps"]] == [
        "clear-leftovers", "run-pre", "run-pre", "snapshot-volume", "copy-volume"]
    step = operation["steps"][2]
    assert step["target"] == "shop-db" and step["timeout"] == 300 + pre.GRACE + 60
    assert step["summary"].startswith("pre in db: sh -c 'pg_dump shop > ")
    # What they printed is in the instance's own volume until it is deleted.
    assert sim.logs == probed


FAILURES = [
    ((1, "pg_dump: error: connection refused"), "it ended with code 1"),
    ((124, ""), "it did not end in 300 s and was stopped"),
    ((127, "timeout: failed to run command"), "a command was not found"),
    ((126, ""), "Command not executable"),
    ((137, "Killed"), "it ended with code 137"),
]


@pytest.mark.parametrize("answer, reason", FAILURES)
def test_one_that_fails_fails_the_backup_before_it_freezes_anything(api, prepared, sim, answer,
                                                                    reason):
    probed = dict(sim.logs)
    sim.exec_rules = lambda name, command: answer if name == "shop-db" else None
    backup, operation = back_up(api)
    assert backup["status"] == "failed"
    first = backup["error"].splitlines()[0]
    assert first.startswith("step 3 (") and f"): the command in db: {reason}" in first
    assert answer[1] in backup["error"]
    assert [s["status"] for s in operation["steps"]] == [
        "succeeded", "succeeded", "failed", "skipped", "skipped"]
    assert frozen(sim) == 0
    assert sim.logs == probed


def test_one_in_an_instance_that_is_stopped_fails_the_backup(api, prepared, sim):
    sim.instance("shop-db")["status"] = "Stopped"
    backup, _ = back_up(api)
    assert backup["status"] == "failed" and "not running" in backup["error"]
    assert frozen(sim) == 0


def test_one_whose_end_is_not_known_stops_the_backup(api, prepared, sim):
    """Incus forgets an exec that ended a few seconds ago, and its exit code with it."""
    sim.vanish.add("Executing command")
    backup, _ = back_up(api)
    assert backup["status"] == "unknown" and "no longer knows how it ended" in backup["error"]
    assert frozen(sim) == 0


@pytest.mark.parametrize("instances, how", [(0, "none"), (2, "more than one")])
def test_a_service_without_its_one_instance_takes_no_backup(api, prepared, sim, instances, how):
    database = sim.instances.pop(("default", "shop-db"))
    for number in range(instances):
        sim.instances[("default", f"shop-db-{number}")] = {**database, "name": f"shop-db-{number}"}
    refused = api.post(URL, json={}, headers=OPERATOR)
    assert refused.status_code == 409 and refused.get_json()["title"] == "Service missing"
    assert how in refused.get_json()["detail"]
    assert api.get(URL, headers=VIEWER).get_json()["backups"] == []


# -- what an error shows --------------------------------------------------------------------------

def test_no_secret_is_in_the_error_wherever_the_text_is_cut(api, prepared, sim, stacks_app):
    """An error keeps the last 1,800 characters of each stream. They begin inside a secret."""
    with stacks_app.app_context():
        secret = stacks.secret_values(stacks.get_stack("shop").id)["db-password"]
    printed = "x" * 3000 + secret + "y" * (1800 - 10)
    sim.exec_rules = lambda name, command: (
        (1, f"password={secret} " + printed, printed) if name == "shop-db" else None)
    backup, operation = back_up(api)
    text = backup["error"] + json.dumps(operation)
    assert "yyyy" in text and "stdout:" in text and "***" in text
    assert not [size for size in range(4, len(secret) + 1) if secret[-size:] in text]


def test_the_value_a_secret_had_before_is_hidden_too(api, put, plan, apply, nightly, sim,
                                                       stacks_app):
    """An instance keeps the values it was created with, and that is what a command prints."""
    text = COMMANDS
    for after, line in (("{generate: {length: 24}}\n", "    token: {provided: true}\n"),
                        ("POSTGRES_DB: shop\n", "        TOKEN: {secret: token}\n")):
        text = text.replace(after, after + line)
    apply(plan(kind="delete", last_backup="none")["id"])

    def set_token(value):
        assert api.put("/api/v1/stacks/shop/secrets/token", json={"value": value},
                       headers=OPERATOR).status_code == 200
    assert put(text).status_code == 201
    set_token("the-first-token")
    assert apply(plan()["id"])["status"] == "completed"
    for value in ("the-second-token", "the-third-token"):
        set_token(value)
    sim.exec_rules = lambda name, command: (
        (1, " ".join(f"TOKEN={ordinal}" for ordinal in (
            "the-first-token", "the-second-token", "the-third-token")))
        if name == "shop-db" and command[0] == "timeout" else None)
    backup, operation = back_up(api)
    assert backup["status"] == "failed" and "TOKEN=*** TOKEN=*** TOKEN=***" in backup["error"]
    assert "-token" not in json.dumps([backup, operation])
    with stacks_app.app_context():
        assert stacks.secret_values(stacks.get_stack("shop").id)["token"] == "the-third-token"


@pytest.fixture
def context():
    def context(*secrets):
        return StepContext(SimpleNamespace(timeout_seconds=60), None, {}, None, secrets)
    return context


def test_the_rest_of_a_secret_that_was_cut_is_removed(context):
    ctx = context("a-long-secret", "secret-too", "")
    assert ctx.redacted_end("�ong-secret and more", 100, cut=True) == " and more"
    assert ctx.redacted_end("o was the last letter", 100, cut=True) == " was the last letter"
    assert ctx.redacted_end("a-long-secret was printed", 8, cut=True) == " printed"
    # A text that is whole loses nothing but the secrets in it.
    assert ctx.redacted_end("o a-long-secret z", 100, cut=False) == "o *** z"
    # One secret in another: the longer one goes first.
    assert context("abc", "xxabcxx").redacted_end("-xxabcxx-", 100, cut=False) == "-***-"


# -- how it ended, and what an earlier run left ---------------------------------------------------

@pytest.mark.parametrize("code, ran, reason", [
    (124, 300, "it did not end in 300 s"),
    (137, 311, "it did not end in 300 s"),              # it ignored the TERM
    (143, 300.5, "it did not end in 300 s"),            # the same, under busybox
    (137, 299, "it ended with code 137"),               # something else killed it
    (143, 12, "it ended with code 143"),
    (2, 400, "it ended with code 2"),
    (None, 5, "Incus did not say how it ended"),
])
def test_how_a_command_ended(code, ran, reason):
    assert pre._reason(code, "", ran, 300).startswith(reason)


class _Incus:
    """Answers each exec, and what was recorded of an earlier one."""

    def __init__(self, *outcomes):
        self.outcomes, self.started = list(outcomes), 0

    def scope(self, project, target):
        return project, target

    def exec(self, *_):
        self.started += 1
        return SimpleNamespace(path=f"/1.0/operations/{self.started}", id=str(self.started))

    def wait(self, operation, timeout):
        outcome, code = self.outcomes.pop(0)
        return OperationResult(operation, outcome, metadata={"return": code})


@pytest.mark.parametrize("outcomes, started, status", [
    # A worker that died is followed by one that waits for the command it had started.
    ([(Outcome.SUCCESS, 0)], 0, "succeeded"),
    ([(Outcome.SUCCESS, 3)], 0, "failed"),
    ([(Outcome.TIMED_OUT, None)], 0, "unknown"),
    # Incus forgot it: how it ended is lost, and only another run can say the dump is good.
    ([(Outcome.VANISHED, None), (Outcome.SUCCESS, 0)], 1, "succeeded"),
    ([(Outcome.VANISHED, None), (Outcome.VANISHED, None)], 1, "unknown"),
])
def test_a_command_an_earlier_worker_started_is_waited_for(monkeypatch, outcomes, started,
                                                            status):
    incus = _Incus(*outcomes)
    fake = SimpleNamespace(session=SimpleNamespace(
        get=lambda *_: SimpleNamespace(stack_id="s", revision=1), commit=lambda: None))
    monkeypatch.setattr(pre, "db", fake)
    monkeypatch.setattr("domains.operations.dispatcher.db", fake)
    step = SimpleNamespace(timeout_seconds=pre.step_timeout(300), incus_operation=None, params={
        "project": "default", "member": "node01", "name": "shop-db", "service": "db",
        "exec": ["sync"], "limit": 300})
    ctx = StepContext(step, incus, {"backup": "b"}, "/1.0/operations/before")
    assert pre.run_pre(ctx).status == status and incus.started == started


def test_a_log_that_stays_does_not_change_how_the_command_ended(api, prepared, sim, monkeypatch):
    monkeypatch.setattr(sim, "_delete_exec_log", lambda *_: httpx.Response(
        500, json={"type": "error", "error": "busy", "error_code": 500, "metadata": None}))
    backup, operation = back_up(api)
    assert backup["status"] == "stored"
    assert "could not be read or removed" in operation["steps"][1]["detail"]
