"""
The steps that make a stack's temporary copy from a backup, prove that it is isolated, start it
and remove it (ADR 0020, "Verification" and "As built: step 5"). How an instance is created,
written to and probed is the stack's (domains/stacks/actions.py): the copy's owner reaches them
through `ctx.extras`, where `stack` is the verification's id and `copy_of` the real stack's.

No instance of a copy starts unless the canary was silent just before, and none goes on running
once it was not.
"""

import time

from domains.backups import description, importing, isolation, room
from domains.backups.models import Verification
from domains.backups.port import Damaged, EngineError
from domains.cluster.models import Cluster
from domains.operations.dispatcher import (
    StepContext,
    StepResult,
    failed,
    outcome_result,
    succeeded,
    unknown,
)
from domains.operations.models import Operation, OperationStep
from domains.stacks import actions as stack_actions
from domains.stacks import names
from domains.stacks.actions import Action
from domains.stacks.observe import owned_objects
from infrastructure.database import db
from infrastructure.incus import (
    IncusError,
    IncusUnreachable,
    NotFound,
    Outcome,
    Owner,
    OwnershipError,
    ScopeError,
    users,
)
from infrastructure.incus.ownership import STACK_KEY

# What a step saw of the backup itself (`Verification.finding`).
DAMAGED, NOT_READY = "damaged", "not-ready"
ADDRESS_WAIT = 30                       # seconds the second canary has to get an address in


def _verification(ctx: StepContext) -> Verification:
    return db.session.get(Verification, ctx.extras["stack"])


def _scope(ctx: StepContext):
    params = ctx.step.params
    return ctx.incus.scope(params["project"], target=params["member"])


def _owner(ctx: StepContext, **role) -> Owner:
    return Owner(stack=ctx.extras["stack"], revision=ctx.extras["revision"],
                 copy_of=ctx.extras["copy_of"], **role)


# -- the data -------------------------------------------------------------------------------------

def read_description(ctx: StepContext) -> StepResult:
    """It was read before the first step, for its secrets. This says how that went."""
    try:
        ctx.extras["described"]()
    except (Damaged, description.Unusable) as error:
        return _damaged(ctx, f"the description: {error}")
    except EngineError as error:
        return unknown(f"the description: {error}")
    return succeeded("the description is whole")


def _damaged(ctx: StepContext, detail: str) -> StepResult:
    _verification(ctx).finding = DAMAGED
    return failed(detail)


def _imported(verification: Verification, index: int) -> None:
    volumes = [dict(v) for v in verification.volumes]   # a new list: JSON columns are not watched
    volumes[index]["imported"] = True
    verification.volumes = volumes
    db.session.commit()


def import_copy_volume(ctx: StepContext) -> StepResult:
    verification, index = _verification(ctx), ctx.step.params["index"]
    volume = verification.volumes[index]
    if volume.get("imported"):
        return succeeded(f"{volume['copy']} is already imported")
    try:
        return importing.bring(ctx, _scope(ctx), _owner(ctx, volume=volume["name"]),
                               importing.Arrival.of(volume, volume["name"], volume["copy"]),
                               lambda: _imported(verification, index))
    except importing.NotImported as error:
        return _damaged(ctx, str(error)) if error.damaged else failed(str(error))


# -- the isolated network -------------------------------------------------------------------------

def check_room(ctx: StepContext) -> StepResult:
    """It was asked when the verification was opened, and that may be hours ago."""
    params = ctx.step.params
    problems = room.for_copy(ctx.incus, params["member"], params["books"], params["memory"])
    return failed("; ".join(problems)) if problems else succeeded(f"{params['member']} has room")


def _strangers(ctx: StepContext, network: dict) -> list[str]:
    """Why the network is not this copy's alone."""
    found = []
    for kind, name, project in users(network):
        if kind != "instances":
            found.append(f"{kind} {project}/{name}")
            continue
        instance = ctx.incus.find_instance(ctx.incus.scope(project), name)
        if instance is not None and instance.config.get(STACK_KEY) != ctx.extras["stack"]:
            found.append(f"instance {project}/{name}")
    return [f"network {isolation.NAME} is also used by {', '.join(found)}, which is no part of "
            f"this copy"] if found else []


def prepare_isolation(ctx: StepContext) -> StepResult:
    """The network and its ACL, as they have to be, read back. Both are kept between two copies,
    so one that is there is brought to the same state."""
    params, incus, name = ctx.step.params, ctx.incus, isolation.NAME
    # Two of these at once would create the network twice.
    db.session.execute(db.select(Cluster.id).with_for_update()).all()
    scope = incus.scope(isolation.PROJECT)
    wanted = isolation.network_config(params["dns_domain"])
    incus.create_network(scope, name, isolation.ROLE, config={**wanted, "ipv4.address": "auto"},
                         description=isolation.DESCRIPTION)
    address = incus.network(scope, name).config.get("ipv4.address") or ""
    if "/" not in address:
        return failed(f"network {name} has no subnet of its own (ipv4.address={address!r})")
    if isolation.overlaps(address, params["stacks"]):
        return failed(f"network {name} is on {address}, which overlaps the stacks' network "
                      f"{params['stacks']}")
    egress, ingress = isolation.rules(address)
    incus.put_network_acl(scope, name, isolation.ROLE, egress=egress, ingress=ingress,
                          description=isolation.DESCRIPTION)
    incus.replace_network(scope, name, isolation.ROLE, {**wanted, "security.acls": name})

    network = incus.network(scope, name).data
    acl = incus.find_network_acl(scope, name)
    # Asked without a member, Incus leaves out the keys that each member has of its own, such as
    # an uplink.
    here = incus.network(incus.scope(isolation.PROJECT, target=params["member"]), name).data
    wrong = isolation.differences({**network, "config": {**network["config"], **here["config"]}},
                                  acl.data if acl else {}, params["dns_domain"])
    if network.get("status") != "Created":
        wrong.append(f"network {name} is {network.get('status')}")
    if params["member"] not in (network.get("locations") or []):
        wrong.append(f"network {name} is not on {params['member']}")
    wrong += _strangers(ctx, network)
    if wrong:
        return failed("; ".join(wrong))
    return succeeded(f"network {name} on {address}: nothing gets out of it, by its rules")


def _address_of(ctx: StepContext, name: str) -> str | None:
    """Its IPv4 address, waited for: it has just started."""
    until = time.monotonic() + min(ADDRESS_WAIT, ctx.remaining())
    while True:
        address = stack_actions.address_of(ctx.incus, _scope(ctx), name)
        if address or time.monotonic() >= until:
            return address
        time.sleep(stack_actions.PROBE_INTERVAL)


def _neighbour(ctx: StepContext) -> str | None:
    """The address of a service of the original that runs on this member. None when none does, and
    then there is nothing of it to reach."""
    for obj in owned_objects(ctx.incus, ctx.extras["copy_of"]):
        if obj["kind"] == names.INSTANCE and obj["status"] == "Running" \
                and obj["member"] == ctx.step.params["member"]:
            address = stack_actions.address_of(
                ctx.incus, ctx.incus.scope(obj["project"], target=obj["member"]), obj["name"])
            if address:
                return address
    return None


def _halt(ctx: StepContext) -> str:
    """Stop every service of the copy, which deletes them too, and say how that went. The removal of
    the copy is the next operation, and may have to wait for its turn."""
    scope, stopping, said = _scope(ctx), [], []
    try:
        running = [obj["name"] for obj in owned_objects(ctx.incus, ctx.extras["stack"])
                   if obj["kind"] == names.INSTANCE and obj["service"]
                   and obj["status"] != "Stopped"]
    except (IncusError, IncusUnreachable) as error:
        return f"; what runs of the copy could not be read: {error}"
    for name in running:
        try:
            stopping.append((name, ctx.incus.change_instance_state(
                scope, _owner(ctx), name, "stop", timeout=30, force=True)))
        except (IncusError, IncusUnreachable, OwnershipError) as error:
            said.append(f"{name} could not be stopped: {error}")
    for name, operation in stopping:
        try:
            ended = outcome_result(ctx.wait(operation, 60), f"{name} is stopped")
        except (IncusError, IncusUnreachable) as error:
            ended = unknown(f"{name} may not be stopped: {error}")
        said.append(ended.detail if ended else f"{name} was told to stop")
    return "".join(f"; {what}" for what in said)


def _ask(ctx: StepContext) -> StepResult:
    """Ask the canary. Succeeded: it reached nothing but its own network. After any other end no
    service of the copy goes on running: nobody can say that it is shut in."""
    try:
        result = _asked(ctx)
    except IncusUnreachable as error:
        result = unknown(str(error))
    except (IncusError, OwnershipError, ScopeError) as error:
        result = failed(str(error))
    if result.status == "succeeded":
        return result
    return StepResult(result.status, f"{result.detail}{_halt(ctx)}")


def _asked(ctx: StepContext) -> StepResult:
    about, scope = ctx.step.params["canary"], _scope(ctx)
    network = ctx.incus.network(ctx.incus.scope(isolation.PROJECT), isolation.NAME)
    gateway = network.config["ipv4.address"].partition("/")[0]
    strangers = _strangers(ctx, network.data)
    if strangers:
        return failed("; ".join(strangers))
    other = None
    if about["other"]:
        other = _address_of(ctx, about["other"])
        if other is None:
            return unknown(f"{about['other']} got no address on the isolated network")
    asked = isolation.Questions(
        dns_domain=about["dns_domain"], gateway=gateway, outside=about["outside"],
        member=about["member_address"], member_port=about["member_port"],
        resolver=about["resolver"], other=other, neighbour=_neighbour(ctx))
    operation = ctx.incus.exec(scope, _owner(ctx), about["name"], isolation.command(asked))
    result = ctx.wait(operation, timeout=isolation.SCRIPT_TIMEOUT)
    if result.outcome is not Outcome.SUCCESS:
        return unknown(f"the canary could not be asked: {result.error or result.outcome.value}")
    log = (result.metadata.get("output") or {}).get("1")
    verdict, why = isolation.judge(asked, ctx.incus.exec_log(scope, log) if log else "")
    if verdict == isolation.LEAK:
        return failed(f"not isolated: {why}")
    return succeeded(why) if verdict == isolation.ISOLATED else unknown(why)


def start_canary(ctx: StepContext) -> StepResult:
    params = ctx.step.params
    for step in (stack_actions.create_instance, stack_actions.start_instance):
        result = step(ctx)
        if result.status != "succeeded":
            return result
    return _ask(ctx) if params["canary"] else succeeded(f"{params['name']} is running")


def check_isolation(ctx: StepContext) -> StepResult:
    """Once more, after the last probe: the rules may have gone while the copy ran."""
    return _ask(ctx)


# -- the services ---------------------------------------------------------------------------------

def _unlike(ctx: StepContext) -> list[str]:
    """How the instance differs from what was made of the manifest, its volumes included."""
    params, scope = ctx.step.params, _scope(ctx)
    instance = ctx.incus.find_instance(scope, params["name"])
    if instance is None:
        return ["it does not exist"]
    wrong = isolation.unlike(instance.data, params["config"], params["devices"])
    for name, device in params["devices"].items():
        if name.startswith(names.VOLUME_DEVICE_PREFIX):
            volume = ctx.incus.find_volume(scope, device["pool"], device["source"])
            if volume is None or volume.config.get(STACK_KEY) != ctx.extras["stack"]:
                wrong.append(f"its volume {device['source']} is not the copy's")
    return wrong


def start_copy(ctx: StepContext) -> StepResult:
    """One that already runs, because an earlier run of this step was cut, is held to the same."""
    wrong = _unlike(ctx)
    if wrong:
        return failed(f"{ctx.step.params['name']} is not started: {'; '.join(wrong)}")
    silent = _ask(ctx)
    if silent.status != "succeeded":
        return StepResult(silent.status, f"{ctx.step.params['name']} is not started: "
                                         f"{silent.detail}")
    started = stack_actions.start_instance(ctx)
    return StepResult(started.status, f"{started.detail}; {silent.detail}")


def probe_copy(ctx: StepContext) -> StepResult:
    """A service that does not become ready says something of the backup, unless the member is
    being emptied under it."""
    result, member = stack_actions.probe_ready(ctx), ctx.step.params["member"]
    if result.status != "failed":
        return result
    status = next((m.get("status") for m in ctx.incus.members() if m["server_name"] == member),
                  "gone")
    if status != "Online":
        return unknown(f"{result.detail}; {member} is {status}")
    _verification(ctx).finding = NOT_READY
    return result


# -- removing it ----------------------------------------------------------------------------------

def _recorded(ctx: StepContext) -> list[str]:
    """The Incus operations of the copy's other steps that nobody saw the end of."""
    return list(dict.fromkeys(db.session.execute(
        db.select(OperationStep.incus_operation)
        .join(Operation, Operation.id == OperationStep.operation_id)
        .filter(Operation.verification_id == ctx.extras["stack"],
                OperationStep.id != ctx.step.id,
                OperationStep.incus_operation.is_not(None),
                OperationStep.status != "succeeded").order_by(OperationStep.id)).scalars()))


def _still(ctx: StepContext) -> StepResult | None:
    """Wait for whatever Incus is still doing to the copy: nothing is deleted under it. None
    once there is nothing. A command is not waited for: one that hangs, such as a ready probe on a
    network that answers nothing, ends only with its instance."""
    params = ctx.step.params
    for path in _recorded(ctx):
        found = ctx.incus.find_operation(path)
        if found is None or found.is_exec:
            continue
        if ctx.wait(found).outcome is Outcome.TIMED_OUT:
            return unknown(f"Incus operation {path} is still running; nothing is deleted under it")
    while True:
        running = [found for found in ctx.incus.running_on(
            _scope(ctx), params["instances"], [tuple(volume) for volume in params["volumes"]])
            if not found.is_exec]
        if not running:
            return None
        for operation in running:
            if ctx.wait(operation).outcome is Outcome.TIMED_OUT:
                return unknown(f"Incus is still at work on the copy ({operation.description}); "
                               f"nothing is deleted under it")


def _remove(ctx: StepContext, obj: dict) -> StepResult | None:
    """None when it is gone."""
    scope = ctx.incus.scope(obj["project"], target=obj["member"])
    owner, name = _owner(ctx), obj["name"]
    if obj["kind"] == names.VOLUME:
        ctx.incus.delete_volume(scope, owner, obj["pool"], name)
        return None

    def now() -> str | None:
        found = ctx.incus.find_instance(scope, name)
        return found.data.get("status") if found else None

    try:
        if now() not in (None, "Stopped"):
            ended = outcome_result(ctx.wait(ctx.incus.change_instance_state(
                scope, owner, name, "stop", timeout=30, force=True)), f"{name} stopped")
            if now() not in (None, "Stopped"):
                return ended if ended and ended.status != "succeeded" else unknown(
                    f"{name} still runs")
        if now() is not None:           # it never started: a stop would have deleted it
            ended = outcome_result(ctx.wait(ctx.incus.delete_instance(scope, owner, name)),
                                   f"{name} deleted")
            if now() is not None:
                return ended if ended and ended.status != "succeeded" else unknown(
                    f"{name} is there")
    except NotFound:
        pass                            # it stopped by itself, and Incus deleted it, meanwhile
    return None


def remove_copy(ctx: StepContext) -> StepResult:
    """Everything that carries the copy's id, in any project, by that key and never by name."""
    # A member that was taken out of the cluster does nothing any more, and Incus took what it had
    # off its lists.
    if any(m["server_name"] == ctx.step.params["member"] for m in ctx.incus.members()):
        waiting = _still(ctx)
        if waiting is not None:
            return waiting
    found = owned_objects(ctx.incus, ctx.extras["stack"])
    for obj in found:                       # instances first, by their kind's name
        result = _remove(ctx, obj)
        if result is not None:
            return result
    return succeeded(f"{len(found)} object(s) of the copy removed")


def without_secrets(config: dict) -> dict:
    """What `start-copy` compares: the environment holds secrets, and lets nothing out."""
    return {key: value for key, value in config.items() if not key.startswith("environment.")}


_HOURS = 3600
MAKE = {action.name: action for action in (
    Action("read-description", 900, read_description),
    Action("check-room", 60, check_room),
    Action("import-copy-volume", 24 * _HOURS, import_copy_volume),
    Action("prepare-isolation", 120, prepare_isolation),
    Action("start-canary", 900, start_canary),              # a cold image, like create-instance
    Action("start-copy", 180, start_copy),
    Action("check-isolation", 180, check_isolation),
    Action("probe-ready", 60, probe_copy),                  # the manifest's `timeout` overrides it
    *(stack_actions.ACTIONS[name] for name in ("create-volume", "create-instance",
                                               "write-files")),
)}
REMOVE = {action.name: action for action in (
    Action("remove-copy", _HOURS, remove_copy),
    stack_actions.ACTIONS["verify-released"],
)}
ACTIONS = {**MAKE, **REMOVE}
