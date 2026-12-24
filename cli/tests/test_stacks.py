"""The stack commands against a scripted API: what they send, print and exit with."""

import io
import json

import httpx
import pytest

from corral_cli import stacks
from corral_cli.main import main

MANIFEST = "apiVersion: corral/v1\nkind: Stack\nmetadata: {name: shop, project: default}\n"
PLAN = {"id": "p-1", "kind": "apply", "stack": "shop", "member": "node01", "revision": 2,
        "from_revision": None, "books": {"corral": 14 * 2**30}, "notes": [],
        "actions": [{"summary": "+ volume pgdata  2GiB on corral"},
                    {"summary": "+ db  docker.io/library/postgres:16, 1 CPU, 512MiB, disk 4GiB"},
                    {"summary": "  db: start"}]}


class Api:
    """Answers by (method, path); a list answers in turn, the last one repeating."""

    def __init__(self, routes):
        self.routes = routes
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        answer = self.routes.get((request.method, request.url.path))
        if answer is None:
            return httpx.Response(404, json={"title": "Not Found"})
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        status, body = answer
        return httpx.Response(status, json=body)

    def body(self, method, path):
        for request in self.requests:
            if request.method == method and request.url.path == path:
                return json.loads(request.content)
        return None


def run(api, *argv):
    return main(["--url", "http://corral", "--token", "t", *argv],
                transport=httpx.MockTransport(api))


@pytest.fixture
def manifest(tmp_path):
    path = tmp_path / "shop.yaml"
    path.write_text(MANIFEST)
    return str(path)


def test_validate_prints_each_problem_with_its_path(manifest, capsys):
    api = Api({("POST", "/api/v1/stacks/validate"): (422, {"valid": False, "problems": [
        {"path": "spec", "message": "'spec' is a required property"}]})})
    assert run(api, "validate", manifest) == 1
    assert f"{manifest}: spec: 'spec' is a required property" in capsys.readouterr().err
    assert api.body("POST", "/api/v1/stacks/validate") == {"manifest": MANIFEST}


def test_a_plan_that_only_changes_the_backups_still_asks_to_be_applied(manifest, capsys):
    """Its schedule starts with the apply, and not when the manifest is stored."""
    note = "backups: `0 3 * * *` to nas, keeps daily 7, volumes pgdata"
    answers = {
        ("POST", "/api/v1/stacks/validate"): (200, {"valid": True, "name": "shop"}),
        ("PUT", "/api/v1/stacks/shop"): (201, {"revision": {"number": 2}, "created": True})}
    changed = {**PLAN, "from_revision": 1, "actions": [], "books": {}, "notes": [note]}
    for plan, expected in (
            (changed, ["nothing changes in Incus", "apply it to put revision 2 into effect"]),
            ({**changed, "notes": []}, ["nothing to do", "to record revision 2 as applied"]),
            ({**changed, "from_revision": 2}, ["nothing to do", "to record revision 2"])):
        api = Api({**answers, ("POST", "/api/v1/stacks/shop/plans"): (201, plan)})
        assert run(api, "plan", manifest) == 0
        out = capsys.readouterr().out
        assert all(line in out for line in [*expected, "corral apply p-1", *plan["notes"]])


def test_plan_stores_the_revision_exactly_as_written_and_prints_the_plan(manifest, capsys):
    api = Api({
        ("POST", "/api/v1/stacks/validate"): (200, {"valid": True, "name": "shop"}),
        ("PUT", "/api/v1/stacks/shop"): (201, {"revision": {"number": 2}, "created": True}),
        ("POST", "/api/v1/stacks/shop/plans"): (201, PLAN),
    })
    assert run(api, "plan", manifest, "-m", "first") == 0
    out = capsys.readouterr().out
    assert "revision 2 stored" in out
    assert "stack shop · revision 2 (new) · member node01 · plan p-1" in out
    assert "+ volume pgdata  2GiB on corral" in out
    assert "books: 14GiB on corral" in out
    assert "corral apply p-1" in out
    assert api.body("PUT", "/api/v1/stacks/shop") == {"manifest": MANIFEST, "message": "first"}
    assert api.body("POST", "/api/v1/stacks/shop/plans") == {"kind": "apply"}


def test_a_refused_plan_lists_its_problems(manifest, capsys):
    api = Api({
        ("POST", "/api/v1/stacks/validate"): (200, {"valid": True, "name": "shop"}),
        ("PUT", "/api/v1/stacks/shop"): (200, {"revision": {"number": 1}, "created": False}),
        ("POST", "/api/v1/stacks/shop/plans"): (409, {
            "title": "Plan refused", "detail": "1 problem(s)",
            "problems": ["instance default/shop-db already exists and belongs to nobody"]}),
    })
    assert run(api, "plan", manifest) == 1
    err = capsys.readouterr().err
    assert "Plan refused: 1 problem(s)" in err
    assert "  instance default/shop-db already exists" in err


def test_plan_delete(capsys):
    plan = {**PLAN, "kind": "delete", "revision": None, "books": {},
            "actions": [{"summary": "- volume pgdata: delete shop-pgdata (2GiB, its data is "
                                    "lost)"}]}
    api = Api({("POST", "/api/v1/stacks/shop/plans"): (201, plan)})
    assert run(api, "plan", "--delete", "shop") == 0
    out = capsys.readouterr().out
    assert "delete stack shop" in out and "its data is lost" in out
    assert api.body("POST", "/api/v1/stacks/shop/plans") == {"kind": "delete"}


LAST = {"state": "take", "asked": "readable", "manifest": "readable", "by": "manifest",
        "target": "nas", "backup": None, "volumes": ["pgdata"], "lost": [], "pre": 0}


@pytest.mark.parametrize("last, line", [
    (LAST, "last backup: pgdata to nas, readable before anything is destroyed"),
    ({**LAST, "pre": 2, "asked": "verified"},
     "last backup: pgdata to nas, after 2 pre command(s), verified before"),
    ({**LAST, "state": "reuse", "backup": "b-1"}, "last backup: b-1 on nas, taken by a delete"),
    ({**LAST, "state": "skipped", "by": "plan"}, "last backup: none, because this plan says so"),
    ({**LAST, "state": "skipped"}, "last backup: none, because the manifest says so"),
    ({**LAST, "state": "none"}, "last backup: none, the applied revision declares no backups"),
])
def test_a_delete_plan_begins_with_its_last_backup(last, line, capsys):
    plan = {**PLAN, "kind": "delete", "revision": None, "books": {}, "last_backup": last}
    api = Api({("POST", "/api/v1/stacks/shop/plans"): (201, plan)})
    assert run(api, "plan", "--delete", "shop", "--last-backup", "stored") == 0
    out = capsys.readouterr().out
    assert line in out and out.index(line) < out.index(PLAN["actions"][0]["summary"])
    assert api.body("POST", "/api/v1/stacks/shop/plans") == {"kind": "delete",
                                                             "last_backup": "stored"}


def test_a_delete_that_is_refused_says_what_would_be_accepted(manifest, capsys):
    api = Api({("POST", "/api/v1/stacks/shop/plans"): (409, {
        "title": "Plan refused", "detail": "1 problem(s)", "problems": ["db has a GPU"],
        "last_backup": {"asked": "verified", "manifest": "verified",
                        "offers": ["readable", "none"]}})})
    assert run(api, "plan", "--delete", "shop") == 1
    err = capsys.readouterr().err
    assert "  db has a GPU\n" in err and "--last-backup readable or none" in err
    assert run(api, "plan", manifest, "--last-backup", "none") == 1
    assert "goes with --delete" in capsys.readouterr().err


@pytest.mark.parametrize("ends, code", [
    (("completed", "completed", "completed"), 0), (("completed", "failed"), 1),
    (("completed", "completed", "unknown"), 2),
    # A verification that failed is followed by the removal of its copy.
    (("failed", "completed"), 1)])
@pytest.mark.parametrize("command", [("apply", "p-1"), ("operation", "7", "--wait")])
def test_the_operations_that_follow_are_followed(command, ends, code, capsys):
    chain = {7 + i: {**_operation(status, [(f"step of {7 + i}", "succeeded", "")]),
                     "id": 7 + i, "kind": f"kind-{i}",
                     "next": 8 + i if i + 1 < len(ends) else None}
             for i, status in enumerate(ends)}
    api = Api({("POST", "/api/v1/plans/p-1/apply"): (202, chain[7]),
               **{("GET", f"/api/v1/operations/{id_}"): (200, operation)
                  for id_, operation in chain.items()}})
    assert run(api, *command, "--interval", "0") == code
    out = capsys.readouterr().out
    assert all(f"✓ step of {id_}" in out and f"operation {id_}: {operation['status']}" in out
               for id_, operation in chain.items())


@pytest.mark.parametrize("status, code", [("failed", 1), ("unknown", 2)])
def test_a_delete_that_stopped_after_what_completed_is_no_success(status, code, capsys):
    """Every operation completed. The stack is still there."""
    stored = {**_operation("completed", []), "kind": "backup-store", "next": None,
              "stopped": {"status": status, "error": "Cannot be verified now: no memory"}}
    api = Api({("POST", "/api/v1/plans/p-1/apply"): (202, stored)})
    assert run(api, "apply", "p-1", "--interval", "0") == code
    err = capsys.readouterr().err
    assert "nothing of the stack was destroyed" in err and "no memory" in err


def _operation(status, steps):
    return {"id": 7, "stack": "shop", "status": status, "error": None,
            "steps": [{"position": i, "summary": s, "status": st, "detail": d}
                      for i, (s, st, d) in enumerate(steps)]}


def test_apply_follows_the_steps_and_exits_by_outcome(capsys):
    running = _operation("running", [("+ volume pgdata", "succeeded", ""),
                                     ("+ db", "running", "")])
    done = _operation("completed", [("+ volume pgdata", "succeeded", ""),
                                    ("+ db", "succeeded", "")])
    api = Api({("POST", "/api/v1/plans/p-1/apply"): (202, running),
               ("GET", "/api/v1/operations/7"): (200, done)})
    assert run(api, "apply", "p-1", "--interval", "0") == 0
    out = capsys.readouterr().out
    assert out.count("✓ + volume pgdata") == 1       # each step printed once
    assert "✓ + db" in out and "operation 7: completed" in out


@pytest.mark.parametrize("status,code", [("failed", 1), ("unknown", 2)])
def test_a_failed_or_unknown_apply_says_so(status, code, capsys):
    finished = _operation(status, [("+ db", "failed" if code == 1 else "unknown", "why")])
    finished["error"] = "step 1 (+ db): why"
    api = Api({("POST", "/api/v1/plans/p-1/apply"): (202, finished)})
    assert run(api, "apply", "p-1") == code
    captured = capsys.readouterr()
    assert "why" in captured.out and "step 1 (+ db): why" in captured.err


def test_a_stale_plan_is_refused(capsys):
    api = Api({("POST", "/api/v1/plans/p-1/apply"): (409, {"title": "Plan is stale",
                                                           "detail": "Plan again."})})
    assert run(api, "apply", "p-1") == 1
    assert "Plan is stale: Plan again." in capsys.readouterr().err


def test_a_secret_comes_from_stdin_never_argv(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("s3cr3t\n"))
    api = Api({("PUT", "/api/v1/stacks/shop/secrets/smtp"): (200, {"set": True})})
    assert run(api, "secret", "set", "shop", "smtp") == 0
    assert api.body("PUT", "/api/v1/stacks/shop/secrets/smtp") == {"value": "s3cr3t"}
    assert "s3cr3t" not in str(api.requests[0].url)
    assert "s3cr3t" not in capsys.readouterr().out


def test_stacks_lists_status_and_revisions(capsys):
    api = Api({("GET", "/api/v1/stacks"): (200, {"stacks": [
        {"name": "shop", "status": "active", "applied_revision": 2, "latest_revision": 3,
         "project": "default", "member": "node01"}]})})
    assert run(api, "stacks") == 0
    assert "shop" in capsys.readouterr().out


def test_an_unreachable_server_exits_3(capsys):
    def refuse(request):
        raise httpx.ConnectError("refused", request=request)
    assert main(["--url", "http://corral", "--token", "t", "stacks"],
                transport=httpx.MockTransport(refuse)) == 3


def test_sizes():
    assert stacks._size(14 * 2**30) == "14GiB"
    assert stacks._size(1536 * 2**20) == "1.5GiB"


def test_resume_queues_the_operation_again_and_follows_it(capsys):
    done = _operation("completed", [("+ db", "succeeded", "instance shop-db is already there")])
    api = Api({("POST", "/api/v1/operations/7/resume"): (202, done)})
    assert run(api, "operation", "7", "--resume") == 0
    assert "operation 7 queued again" in capsys.readouterr().out
