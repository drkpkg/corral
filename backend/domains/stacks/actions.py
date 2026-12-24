"""
What each step of a stack operation does (ADR 0005). Every action states its timeout here, and
converges: run twice, it reaches the same state, so a worker that restarts mid-operation redoes
only what is missing. "Already there with our keys" is success; "there with someone else's keys,
or none" is a conflict, refused by the ownership guard (ADR 0009).

A handler never sets the step's status and never records an Incus operation itself: it returns a
result, and waits through `ctx.wait`, which belongs to the dispatcher
(domains/operations/dispatcher.py).

Secrets are rendered here, just before the call that carries them to Incus in a request body
(domains/stacks/interpolation.py). They are never in the step's params.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass

from domains.ingress.routes import RELOAD, VALIDATE, owner_of
from domains.operations.dispatcher import (
    StepContext,
    StepResult,
    failed,
    outcome_result,
    succeeded,
    unknown,
)
from domains.stacks import interpolation, vantage
from infrastructure import probes
from infrastructure.incus import (
    IncusError,
    IncusUnreachable,
    Outcome,
    Owner,
    OwnershipError,
    ScopeError,
)
from infrastructure.incus.ownership import STACK_KEY


@dataclass(frozen=True)
class Action:
    name: str
    timeout: int                     # seconds, unless the plan states one (a ready probe)
    run: Callable[[StepContext], StepResult]


PROBE_INTERVAL = 2.0


def _scope(ctx: StepContext):
    params = ctx.step.params
    cache = ctx.extras.setdefault("scopes", {})
    key = (params["project"], params["member"])
    if key not in cache:
        cache[key] = ctx.incus.scope(params["project"], target=params["member"])
    return cache[key]


def _owner(ctx: StepContext) -> Owner:
    params = ctx.step.params
    return Owner(stack=ctx.extras["stack"], revision=ctx.extras["revision"],
                 service=params.get("service"), volume=params.get("volume"),
                 slot=params.get("slot"), copy_of=ctx.extras.get("copy_of"))


def _ours(config: dict, ctx: StepContext) -> bool:
    return (config or {}).get(STACK_KEY) == ctx.extras["stack"]


def _secrets(ctx: StepContext) -> dict:
    return ctx.extras["secrets"]()


def _render(value: str, ctx: StepContext) -> str:
    return interpolation.render(value, {}, _secrets(ctx))


# -- volumes ------------------------------------------------------------------------------------

def create_volume(ctx: StepContext) -> StepResult:
    params, scope = ctx.step.params, _scope(ctx)
    existing = ctx.incus.find_volume(scope, params["pool"], params["name"])
    if existing is not None:
        if _ours(existing.config, ctx):
            return succeeded(f"volume {params['name']} is already there")
        raise OwnershipError(f"volume {params['name']} exists and is not this stack's")
    ctx.incus.create_volume(scope, _owner(ctx), params["pool"], params["name"],
                            size=params["size"])
    return succeeded(f"volume {params['name']} created ({params['size']} on {params['pool']})")


def delete_volume(ctx: StepContext) -> StepResult:
    params, scope = ctx.step.params, _scope(ctx)
    if ctx.incus.find_volume(scope, params["pool"], params["name"]) is None:
        return succeeded(f"volume {params['name']} is already gone")
    ctx.incus.delete_volume(scope, _owner(ctx), params["pool"], params["name"])
    return succeeded(f"volume {params['name']} deleted")


# -- instances ----------------------------------------------------------------------------------

def _settle_vanished(ctx: StepContext, what: str, done: Callable[[], bool]) -> StepResult:
    """The Incus operation is gone (finished 5 to 8 s ago, or incusd restarted). Observe the
    object: if it is in the state the step wanted, the step succeeded; otherwise nobody knows."""
    if done():
        return succeeded(f"{what} (its Incus operation vanished; the object confirms it)")
    return unknown(f"{what}: the Incus operation vanished and the object does not confirm it")


def _wait(ctx: StepContext, operation, what: str, done: Callable[[], bool],
          timeout: float | None = None) -> StepResult:
    result = ctx.wait(operation, timeout)
    settled = outcome_result(result, what)
    return settled if settled is not None else _settle_vanished(ctx, what, done)


def _instance(ctx: StepContext):
    return ctx.incus.find_instance(_scope(ctx), ctx.step.params["name"])


def _status(ctx: StepContext) -> str | None:
    found = _instance(ctx)
    return None if found is None else found.data.get("status")


def create_instance(ctx: StepContext) -> StepResult:
    params, scope = ctx.step.params, _scope(ctx)
    name = params["name"]

    def exists() -> bool:
        found = ctx.incus.find_instance(scope, name)
        return found is not None and _ours(found.config, ctx)

    if ctx.previous_operation:
        # An earlier run started the create and recorded it: wait on that one, not a new one.
        result = ctx.wait_recorded(ctx.previous_operation)
        settled = outcome_result(result, f"instance {name} created")
        if settled is not None:
            return settled
    existing = ctx.incus.find_instance(scope, name)
    if existing is not None:
        if _ours(existing.config, ctx):
            return succeeded(f"instance {name} is already there")
        raise OwnershipError(f"instance {name} exists and is not this stack's")
    config = {key: _render(value, ctx) for key, value in params["config"].items()}
    operation = ctx.incus.create_instance(
        scope, _owner(ctx), name, source=params["source"], config=config,
        devices=params["devices"], type_=params["type"], profiles=params["profiles"],
        ephemeral=params.get("ephemeral", False))
    return _wait(ctx, operation, f"instance {name} created", exists)


def write_files(ctx: StepContext) -> StepResult:
    params, scope = ctx.step.params, _scope(ctx)
    for item in params["files"]:
        ctx.incus.push_file(scope, _owner(ctx), params["name"], item["path"],
                            _render(item["content"], ctx).encode(), mode=item["mode"],
                            uid=item["uid"], gid=item["gid"])
    return succeeded(f"{len(params['files'])} file(s) written to {params['name']}")


def start_instance(ctx: StepContext) -> StepResult:
    params = ctx.step.params
    name = params["name"]
    status = _status(ctx)
    if status == "Running":
        return succeeded(f"instance {name} is already running")
    if status is None:
        return failed(f"instance {name} does not exist")
    operation = ctx.incus.change_instance_state(_scope(ctx), _owner(ctx), name, "start")
    return _wait(ctx, operation, f"instance {name} started", lambda: _status(ctx) == "Running")


def stop_instance(ctx: StepContext) -> StepResult:
    params = ctx.step.params
    name = params["name"]
    status = _status(ctx)
    if status is None:
        return succeeded(f"instance {name} is already gone")
    if status == "Stopped":
        return succeeded(f"instance {name} is already stopped")
    operation = ctx.incus.change_instance_state(_scope(ctx), _owner(ctx), name, "stop",
                                                timeout=30, force=True)
    return _wait(ctx, operation, f"instance {name} stopped",
                 lambda: _status(ctx) in (None, "Stopped"))


def delete_instance(ctx: StepContext) -> StepResult:
    params = ctx.step.params
    name = params["name"]
    if _instance(ctx) is None:
        return succeeded(f"instance {name} is already gone")
    operation = ctx.incus.delete_instance(_scope(ctx), _owner(ctx), name)
    return _wait(ctx, operation, f"instance {name} deleted", lambda: _instance(ctx) is None)


# -- probes -------------------------------------------------------------------------------------

def address_of(incus, scope, name: str) -> str | None:
    """The IPv4 address of an instance's `eth0`. A VM's guest may have given the interface
    another name (`enp5s0`), so it is found by its MAC, which Incus chose and keeps."""
    network = incus.instance_state(scope, name).get("network") or {}
    found = network.get("eth0")
    if found is None and network:
        instance = incus.find_instance(scope, name)
        mac = instance.config.get("volatile.eth0.hwaddr") if instance else None
        found = next((nic for nic in network.values() if mac and nic.get("hwaddr") == mac), None)
    for address in (found or {}).get("addresses") or []:
        if address.get("family") == "inet" and address.get("scope") == "global":
            return address.get("address")
    return None


def _probe_once(ctx: StepContext, probe: dict) -> tuple[str, str]:
    """An error of Incus is not the service's answer. A service whose instance has stopped did
    answer: it is not ready."""
    try:
        result = _probe(ctx, probe)
        if result[0] != probes.UNKNOWN:
            return result
        status, why = _status(ctx), result[1]
    except (IncusError, IncusUnreachable, ScopeError) as error:
        why = str(error)
        try:
            status = _status(ctx)
        except (IncusError, IncusUnreachable):
            return probes.UNKNOWN, why
    if status == "Running":
        return probes.UNKNOWN, why
    return probes.FAIL, f"its instance is {(status or 'gone').lower()} ({why})"


def _probe(ctx: StepContext, probe: dict) -> tuple[str, str]:
    if "exec" in probe:
        operation = ctx.incus.exec(_scope(ctx), _owner(ctx), ctx.step.params["name"],
                                   probe["exec"])
        result = ctx.wait(operation, timeout=min(30.0, ctx.remaining()))
        if result.outcome is not Outcome.SUCCESS:
            return probes.UNKNOWN, f"exec could not run: {result.error or result.outcome.value}"
        code = result.metadata.get("return")
        if code == 0:
            return probes.PASS, "exec returned 0"
        return probes.FAIL, f"exec returned {code}"
    address = address_of(ctx.incus, _scope(ctx), ctx.step.params["name"])
    if address is None:
        return probes.UNKNOWN, "the instance has no IPv4 address on eth0 yet"
    if "tcp" in probe:
        return vantage.of(ctx).tcp(address, probe["tcp"]["port"])
    http = probe["http"]
    return vantage.of(ctx).http(address, http["port"], http["path"], http["expect"])


def probe_ready(ctx: StepContext) -> StepResult:
    """Passes as soon as the probe passes. When the time runs out, the last result decides:
    `fail` fails the step, `unknown` (the probe could not run) leaves it unknown."""
    probe, name = ctx.step.params["probe"], ctx.step.params["name"]
    attempts, last = 0, (probes.UNKNOWN, "not run")
    while True:
        attempts += 1
        last = _probe_once(ctx, probe)
        if last[0] == probes.PASS:
            return succeeded(f"{name} ready after {attempts} attempt(s): {last[1]}")
        if ctx.remaining() <= PROBE_INTERVAL:
            break
        time.sleep(PROBE_INTERVAL)
    timeout = ctx.step.timeout_seconds
    if last[0] == probes.FAIL:
        return failed(f"{name} not ready in {timeout}s ({attempts} attempts): {last[1]}")
    return unknown(f"{name}: the ready probe could not run in {timeout}s: {last[1]}")


# -- routes (ADR 0007) --------------------------------------------------------------------------
#
# A route file lives in the ingress instance, which belongs to the ingress stack: the ownership
# guard checks the instance against that stack, and the file's header against this one.

def _ingress_owner(ctx: StepContext) -> Owner:
    return Owner(stack=ctx.step.params["ingress_stack"], revision=0, service="caddy")


def _caddy(ctx: StepContext, command: list[str]) -> tuple[int | None, str]:
    """Run caddy in the ingress through exec: (exit code, what it said on stderr)."""
    scope = _scope(ctx)
    operation = ctx.incus.exec(scope, _ingress_owner(ctx), ctx.step.params["name"], command)
    result = ctx.wait(operation, timeout=min(60.0, ctx.remaining()))
    if result.outcome is not Outcome.SUCCESS:
        return None, result.error or result.outcome.value
    said = ""
    output = (result.metadata.get("output") or {}).get("2")
    if output:
        said = ctx.incus.exec_log(scope, output)
    return result.metadata.get("return"), said.strip().splitlines()[-1][-500:] if said else ""


def _route_file(ctx: StepContext) -> bytes | None:
    content = ctx.incus.read_file(_scope(ctx), ctx.step.params["name"], ctx.step.params["path"])
    return content if isinstance(content, bytes) else None


def _check_header(ctx: StepContext, content: bytes | None) -> None:
    if content is None:
        return
    holder = owner_of(content)
    if holder != ctx.extras["stack"]:
        raise OwnershipError(f"{ctx.step.params['path']} in the ingress belongs to "
                             f"{'stack ' + holder if holder else 'nobody (written by hand)'}")


def write_route(ctx: StepContext) -> StepResult:
    """Write the file, validate the whole configuration, and reload. A file caddy refuses is
    taken back out (or the previous one put back) before anything is reloaded."""
    params, scope = ctx.step.params, _scope(ctx)
    previous = _route_file(ctx)
    _check_header(ctx, previous)
    owner = _ingress_owner(ctx)
    ctx.incus.push_file(scope, owner, params["name"], params["path"],
                        params["content"].encode(), mode="0644")
    code, said = _caddy(ctx, VALIDATE)
    if code != 0:
        if previous is None:
            ctx.incus.delete_file(scope, owner, params["name"], params["path"])
        else:
            ctx.incus.push_file(scope, owner, params["name"], params["path"], previous,
                                mode="0644")
        if code is None:
            return unknown(f"caddy validate could not run: {said}")
        return failed(f"caddy refused the route for {params['host']} and it was taken back "
                      f"out: {said}")
    code, said = _caddy(ctx, RELOAD)
    if code != 0:
        return failed(f"route {params['host']} written and valid, but caddy reload said: "
                      f"{said or code}")
    return succeeded(f"route {params['host']} written and loaded")


def remove_route(ctx: StepContext) -> StepResult:
    params, scope = ctx.step.params, _scope(ctx)
    current = _route_file(ctx)
    if current is None:
        return succeeded(f"route {params['host']} is already gone")
    _check_header(ctx, current)
    ctx.incus.delete_file(scope, _ingress_owner(ctx), params["name"], params["path"])
    if _status(ctx) != "Running":
        return succeeded(f"route {params['host']} removed; the ingress is stopped and reads "
                         f"its routes when it starts")
    code, said = _caddy(ctx, RELOAD)
    if code != 0:
        return failed(f"route {params['host']} removed, but caddy reload said: {said or code}")
    return succeeded(f"route {params['host']} removed")


def check_route(ctx: StepContext) -> StepResult:
    """The route answers from the LAN side: HTTPS with its name, and HTTP redirecting to it.
    The first request of a new name makes caddy issue its certificate, so it is asked again
    until the step's time runs out."""
    params = ctx.step.params
    attempts, last = 0, (probes.UNKNOWN, "not run")
    while True:
        attempts += 1
        last = probes.route(params["address"], params["https_port"], params["http_port"],
                            params["host"])
        if last[0] == probes.PASS or ctx.remaining() <= PROBE_INTERVAL:
            break
        time.sleep(PROBE_INTERVAL)
    if last[0] == probes.PASS:
        return succeeded(last[1])
    if last[0] == probes.FAIL:
        return failed(f"after {attempts} attempt(s): {last[1]}")
    return unknown(f"the route could not be checked from corral's host: {last[1]}")


# -- release ------------------------------------------------------------------------------------

def verify_released(ctx: StepContext) -> StepResult:
    """Nothing in any project still carries this stack's key. Only then is the name free."""
    from domains.stacks.observe import owned_objects
    left = owned_objects(ctx.incus, ctx.extras["stack"])
    if left:
        named = ", ".join(f"{o['kind']} {o['project']}/{o['name']}" for o in left)
        return failed(f"still in Incus with this stack's key: {named}")
    return succeeded("nothing in Incus carries this stack's key")


ACTIONS = {action.name: action for action in (
    Action("create-volume", 60, create_volume),
    Action("create-instance", 900, create_instance),     # a cold OCI pull took 21 s (PLAN 0.4)
    Action("write-files", 60, write_files),
    Action("start-instance", 120, start_instance),
    Action("probe-ready", 60, probe_ready),              # the manifest's `timeout` overrides it
    Action("stop-instance", 90, stop_instance),
    Action("delete-instance", 120, delete_instance),
    Action("delete-volume", 120, delete_volume),
    Action("verify-released", 60, verify_released),
    Action("write-route", 90, write_route),
    Action("remove-route", 90, remove_route),
    Action("check-route", 60, check_route),
)}
