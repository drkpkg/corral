"""
Stacks from the command line (PLAN 2.5): the git-friendly path to the same manifests as the panel
(ADR 0003).

    corral validate shop.yaml          # the schema and references, nothing stored
    corral plan shop.yaml -m "why"     # stores the revision, then prints the plan and its id
    corral apply <plan id>             # applies exactly that plan, and follows its steps
    corral plan --delete shop          # what deleting the stack would destroy
    corral plan --delete shop --last-backup none   # without the last backup its manifest asks for
    corral secret set shop smtp-password   # the value comes from stdin or a prompt, never argv
    corral operation 7 --resume        # after a worker died mid-operation (steps converge)

Exit codes: 0 done, 1 refused or failed, 2 unknown (a step timed out or could not be settled),
3 could not ask.
"""

import getpass
import json
import sys
import time

import httpx

from corral_cli.auth import AuthError

DONE = ("completed", "failed", "unknown")
STEP_MARK = {"succeeded": "✓", "failed": "✗", "unknown": "?", "skipped": "-", "running": "…",
             "pending": " "}


class Refused(Exception):
    def __init__(self, status: int, body: dict):
        super().__init__(body.get("title", f"HTTP {status}"))
        self.status = status
        self.body = body


def call(client, method: str, path: str, body=None) -> dict:
    response = client.request(method, path, json=body)
    try:
        answer = response.json()
    except ValueError:
        raise Refused(response.status_code, {"title": f"HTTP {response.status_code}, not JSON"}) \
            from None
    if response.status_code >= 400:
        raise Refused(response.status_code, answer)
    return answer


def run(args, action) -> int:
    """Open a client, run `action(client)`, and turn every way of failing into an exit code."""
    from corral_cli.main import _client
    try:
        with _client(args) as client:
            return action(client)
    except AuthError as error:
        print(f"corral: {error}", file=sys.stderr)
        return 1
    except Refused as refused:
        body = refused.body
        title = body.get("title") or ("Invalid manifest" if body.get("problems")
                                      else f"HTTP {refused.status}")
        print(f"corral: {title}: {body.get('detail', '')}".rstrip(": "), file=sys.stderr)
        for problem in body.get("problems") or []:
            if isinstance(problem, dict):
                print(f"  {problem.get('path')}: {problem.get('message')}", file=sys.stderr)
            else:
                print(f"  {problem}", file=sys.stderr)
        offers = (body.get("last_backup") or {}).get("offers")
        if offers:
            print(f"  it could be planned now with --last-backup {' or '.join(offers)}",
                  file=sys.stderr)
        return 1
    except httpx.HTTPError as error:
        print(f"corral: could not reach {args.url}: {type(error).__name__}", file=sys.stderr)
        return 3


def _read(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def _size(amount: int) -> str:
    for unit, factor in (("TiB", 2**40), ("GiB", 2**30), ("MiB", 2**20)):
        if amount >= factor:
            return f"{amount / factor:.1f}".rstrip("0").rstrip(".") + unit
    return f"{amount}B"


def _only_notes(plan: dict) -> bool:
    """A new revision that changes nothing in Incus and says what it does change, such as the
    schedule of its backups. It counts once it is applied."""
    return bool(plan["kind"] == "apply" and not plan["actions"] and plan.get("notes")
                and plan.get("revision") != plan.get("from_revision"))


def _last_backup(last: dict) -> str:
    """What becomes of the data of a stack that is to be deleted, in a line."""
    if last["state"] == "take":
        commands = f", after {last['pre']} pre command(s)" if last.get("pre") else ""
        return (f"{', '.join(last['volumes'])} to {last['target']}{commands}, {last['asked']} "
                f"before anything is destroyed")
    if last["state"] == "reuse":
        return (f"{last['backup']} on {last['target']}, taken by a delete that was cut; no new "
                f"one is taken")
    if last["state"] == "skipped":
        return f"none, because {'this plan' if last['by'] == 'plan' else 'the manifest'} says so"
    return "none, the applied revision declares no backups"


def print_plan(plan: dict) -> None:
    revision = plan.get("revision")
    origin = plan.get("from_revision")
    if plan["kind"] == "delete":
        head = f"delete stack {plan['stack']}"
    elif origin is None:
        head = f"stack {plan['stack']} · revision {revision} (new)"
    else:
        head = f"stack {plan['stack']} · revision {origin} → {revision}"
    print(f"{head} · member {plan.get('member') or '-'} · plan {plan['id']}")
    print()
    if plan.get("last_backup"):
        print(f"  last backup: {_last_backup(plan['last_backup'])}")
    if _only_notes(plan):
        print("  nothing changes in Incus; the notes say what this revision changes")
    elif not plan["actions"]:
        print("  nothing to do: Incus already matches")
    for action in plan["actions"]:
        print(f"  {action['summary']}")
    if plan.get("books"):
        print()
        print("  books: " + ", ".join(f"{_size(v)} on {k}" for k, v in plan["books"].items()))
    for route in plan.get("routes") or []:
        print(f"  route: {route['url']} → {route['service']}")
    for note in plan.get("notes") or []:
        print(f"  note: {note}")
    print()


def cmd_validate(args) -> int:
    def action(client):
        try:
            answer = call(client, "POST", "/api/v1/stacks/validate",
                          {"manifest": _read(args.file)})
        except Refused as refused:
            if refused.status != 422 or "problems" not in refused.body:
                raise
            for problem in refused.body["problems"]:
                print(f"{args.file}: {problem['path']}: {problem['message']}", file=sys.stderr)
            return 1
        print(f"{args.file}: valid (stack {answer['name']})")
        return 0
    return run(args, action)


def cmd_plan(args) -> int:
    def action(client):
        asked = {} if args.last_backup is None else {"last_backup": args.last_backup}
        if asked and not args.delete:
            print("corral: --last-backup goes with --delete NAME", file=sys.stderr)
            return 1
        if args.delete:
            name, kind = args.delete, "delete"
        else:
            if not args.file:
                print("corral: plan needs a manifest file, or --delete NAME", file=sys.stderr)
                return 1
            text = _read(args.file)
            checked = call(client, "POST", "/api/v1/stacks/validate", {"manifest": text})
            name, kind = checked["name"], "apply"
            stored = call(client, "PUT", f"/api/v1/stacks/{name}",
                          {"manifest": text, "message": args.message})
            number = stored["revision"]["number"]
            print(f"revision {number} {'stored' if stored['created'] else 'unchanged'}")
        plan = call(client, "POST", f"/api/v1/stacks/{name}/plans", {"kind": kind, **asked})
        if args.json:
            print(json.dumps(plan, indent=2))
            return 0
        print_plan(plan)
        if plan["actions"] or kind == "delete":
            print(f"read it, then: corral apply {plan['id']}")
        else:
            what = "put revision {} into effect" if _only_notes(plan) \
                else "record revision {} as applied"
            print(f"apply it to {what.format(plan.get('revision'))}: corral apply {plan['id']}")
        return 0
    return run(args, action)


def follow(client, operation: dict, interval: float, out=None) -> dict:
    """Print each step once it settles, until the operation does."""
    out = out or sys.stdout
    shown = set()
    while True:
        for step in operation.get("steps") or []:
            if step["status"] in ("pending", "running") or step["position"] in shown:
                continue
            shown.add(step["position"])
            line = f"  {STEP_MARK.get(step['status'], '?')} {step['summary'].strip()}"
            if step["status"] != "succeeded" and step.get("detail"):
                line += f"\n      {step['detail']}"
            print(line, file=out, flush=True)
        if operation["status"] in DONE:
            return operation
        time.sleep(interval)
        operation = call(client, "GET", f"/api/v1/operations/{operation['id']}")


def follow_all(client, operation: dict, interval: float) -> dict:
    """Follow it, and then each one that comes after it, such as the parts of a delete with its
    last backup. Returns how the first ended that did not complete, or the last."""
    decides = None
    while True:
        operation = follow(client, operation, interval)
        print(f"operation {operation['id']}: {operation['status']}")
        # It completed, and the delete it is a part of could not go on after it.
        stopped = operation.get("stopped")
        if stopped:
            print("the delete stopped here; nothing of the stack was destroyed", file=sys.stderr)
        ended = stopped or operation
        if ended.get("error"):
            print(f"  {ended['error']}", file=sys.stderr)
        if decides is None and ended["status"] != "completed":
            decides = ended
        if operation.get("next") is None:
            return decides or operation
        operation = call(client, "GET", f"/api/v1/operations/{operation['next']}")
        print(f"operation {operation['id']} ({operation['kind']})")


def _exit_for(operation: dict) -> int:
    return {"completed": 0, "failed": 1, "unknown": 2}.get(operation["status"], 2)


def cmd_apply(args) -> int:
    def action(client):
        operation = call(client, "POST", f"/api/v1/plans/{args.plan}/apply")
        print(f"operation {operation['id']} on stack {operation['stack']}")
        if args.no_wait:
            return 0
        return _exit_for(follow_all(client, operation, args.interval))
    return run(args, action)


def cmd_operation(args) -> int:
    def action(client):
        if args.resume:
            operation = call(client, "POST", f"/api/v1/operations/{args.id}/resume")
            print(f"operation {operation['id']} queued again")
        else:
            operation = call(client, "GET", f"/api/v1/operations/{args.id}")
        if args.wait or args.resume:
            return _exit_for(follow_all(client, operation, args.interval))
        print(json.dumps(operation, indent=2))
        return 0
    return run(args, action)


def cmd_stacks(args) -> int:
    def action(client):
        stacks = call(client, "GET", "/api/v1/stacks")["stacks"]
        if args.json:
            print(json.dumps(stacks, indent=2))
            return 0
        if not stacks:
            print("no stacks")
        for stack in stacks:
            applied = stack["applied_revision"] or "-"
            print(f"{stack['name']:<30} {stack['status']:<9} rev {applied}/"
                  f"{stack['latest_revision']}  {stack['project']}  {stack['member'] or '-'}")
        return 0
    return run(args, action)


def cmd_stack(args) -> int:
    def action(client):
        print(json.dumps(call(client, "GET", f"/api/v1/stacks/{args.name}"), indent=2))
        return 0
    return run(args, action)


def _secret_value() -> str:
    if not sys.stdin.isatty():
        return sys.stdin.read().rstrip("\n")
    first = getpass.getpass("value: ")
    if first != getpass.getpass("again: "):
        raise Refused(422, {"title": "The two values differ"})
    return first


def cmd_secret_set(args) -> int:
    def action(client):
        value = _secret_value()
        call(client, "PUT", f"/api/v1/stacks/{args.stack}/secrets/{args.secret}",
             {"value": value})
        print(f"secret {args.secret} of {args.stack} is set")
        return 0
    return run(args, action)


def cmd_cluster_settings(args) -> int:
    def action(client):
        changes = {k: v for k, v in (("stack_pool", args.stack_pool),
                                     ("stack_network", args.stack_network),
                                     ("ingress_tls", args.ingress_tls)) if v}
        if not changes:
            print(json.dumps(call(client, "GET", "/api/v1/cluster"), indent=2))
            return 0
        print(json.dumps(call(client, "PUT", "/api/v1/cluster/settings", changes), indent=2))
        return 0
    return run(args, action)


def cmd_ingress_enable(args) -> int:
    def action(client):
        plan = call(client, "POST", f"/api/v1/cluster/members/{args.member}/ingress")
        print_plan(plan)
        print(f"read it, then: corral apply {plan['id']}")
        return 0
    return run(args, action)


def add_commands(commands, cluster_views) -> None:
    validate = commands.add_parser("validate", help="check a manifest; nothing is stored")
    validate.add_argument("file", help="the manifest (- for stdin)")
    validate.set_defaults(func=cmd_validate)

    plan = commands.add_parser("plan", help="store a manifest as a revision and plan it")
    plan.add_argument("file", nargs="?", help="the manifest (- for stdin)")
    plan.add_argument("-m", "--message", help="why this revision")
    plan.add_argument("--delete", metavar="STACK", help="plan deleting a stack instead")
    plan.add_argument("--last-backup", choices=("readable", "stored", "none"),
                      help="with --delete: ask less of the last backup than the manifest does")
    plan.add_argument("--json", action="store_true", help="print the plan as JSON")
    plan.set_defaults(func=cmd_plan)

    apply = commands.add_parser("apply", help="apply a plan you have read, and follow it")
    apply.add_argument("plan", help="the plan id `corral plan` printed")
    apply.add_argument("--no-wait", action="store_true", help="return once it is queued")
    apply.add_argument("--interval", type=float, default=1.0, help=argparse_hidden())
    apply.set_defaults(func=cmd_apply)

    operation = commands.add_parser("operation", help="an operation and its steps")
    operation.add_argument("id", type=int)
    operation.add_argument("--wait", action="store_true", help="follow it until it ends")
    operation.add_argument("--resume", action="store_true",
                           help="queue it again after its worker died, and follow it")
    operation.add_argument("--interval", type=float, default=1.0, help=argparse_hidden())
    operation.set_defaults(func=cmd_operation)

    stacks = commands.add_parser("stacks", help="every stack and its status")
    stacks.add_argument("--json", action="store_true")
    stacks.set_defaults(func=cmd_stacks)
    stack = commands.add_parser("stack", help="one stack: status, secrets, last operation")
    stack.add_argument("name")
    stack.set_defaults(func=cmd_stack)

    secret = commands.add_parser("secret", help="a stack's provided secrets")
    secret_commands = secret.add_subparsers(dest="secret_command", required=True)
    set_ = secret_commands.add_parser("set", help="set a provided secret (stdin or a prompt)")
    set_.add_argument("stack")
    set_.add_argument("secret")
    set_.set_defaults(func=cmd_secret_set)

    ingress = commands.add_parser("ingress", help="a member's ingress (ADR 0007)")
    ingress_commands = ingress.add_subparsers(dest="ingress_command", required=True)
    enable = ingress_commands.add_parser("enable", help="store and plan a member's ingress")
    enable.add_argument("member")
    enable.set_defaults(func=cmd_ingress_enable)

    settings = cluster_views.add_parser("settings",
                                        help="where stacks go, and the ingress TLS mode")
    settings.add_argument("--stack-pool")
    settings.add_argument("--stack-network")
    settings.add_argument("--ingress-tls", choices=["internal"])
    settings.set_defaults(func=cmd_cluster_settings)


def argparse_hidden():
    import argparse
    return argparse.SUPPRESS
