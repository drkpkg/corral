"""
Plan (ADR 0005): read the revision and what Incus holds for the stack (by key, ADR 0009), and
produce the ordered actions an apply would run, with a hash of everything the plan was made
from. A plan is read-only: it writes nothing to Incus and nothing to the database.

Phase 2 plans a stack's creation, a resumed creation (what an interrupted apply left is
observed and not redone), and its deletion. Changing what exists is phase 3, and a plan that
would need it is refused, as is any plan built on something that could not be read (unknown is
not zero). A revision that changes only what nothing in Incus is made from, such as `backups`,
has a plan with no actions: applying it records the revision.
"""

import hashlib
import json
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from domains.backups import declared
from domains.cluster import gpus, observation
from domains.cluster.sizes import parse_size
from domains.ingress.plan import plan_route_removal, plan_routes, routes_still_served
from domains.operations import evidence
from domains.stacks import addresses, interpolation, names, vantage
from domains.stacks.actions import ACTIONS
from domains.stacks.manifest import built
from domains.stacks.models import StackRevision
from domains.stacks.observe import everything, observe, owned_objects, snapshot
from infrastructure.database import db
from infrastructure.incus import IncusError, IncusUnreachable, NotFound, ScopeError

OCI_SERVERS = {"docker.io": "https://docker.io"}
INCUS_IMAGES = "https://images.linuxcontainers.org"
DEFAULT_DNS_DOMAIN = "incus"


class PlanRefused(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass
class PlanResult:
    document: dict
    hash: str
    member: str


@dataclass
class Facts:
    member: str
    member_address: str
    dns_domain: str
    pool: str
    network: str
    subnet: str | None = None
    scope: object = None
    problems: list[str] = field(default_factory=list)


def seconds(duration: str) -> int:
    return int(duration[:-1]) * (60 if duration.endswith("m") else 1)


def plan_hash(document: dict, observed: list, digest: str | None, secrets: list[str]) -> str:
    canonical = json.dumps({"document": document, "observed": observed, "digest": digest,
                            "secrets": secrets}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def planned(name: str, target: str, summary: str, params: dict, timeout: int | None = None):
    return {"action": name, "target": target, "summary": summary, "params": params,
            "timeout": timeout or ACTIONS[name].timeout}


# -- the cluster's facts ------------------------------------------------------------------------

def member_address(member: dict) -> str:
    return urlsplit(member.get("url") or "").hostname or ""


def free_space(incus, member: str) -> dict[str, int | None]:
    """pool -> what is free of it on `member`. A pool that could not be measured has None, and
    one that is not on the member is absent."""
    return {entry["pool"]: entry.get("free")
            for entry in observation.pools(incus).get("pools") or []
            if entry.get("member") == member and entry.get("pool")}


def _free(incus, pool: str, member: str) -> int | None:
    return free_space(incus, member).get(pool)


def _choose_member(incus, cluster, stack, placement: dict) -> tuple[dict | None, list[str]]:
    members = {m["server_name"]: m for m in incus.members()}
    if stack.member:
        member = members.get(stack.member)
        if member is None:
            return None, [f"the stack's member {stack.member} is no longer in the cluster"]
        wanted = placement.get("member")
        group = placement.get("group")
        if (wanted and wanted != stack.member) or (group and group not in member.get("groups",
                                                                                   [])):
            return None, [f"placement {placement} no longer names {stack.member}; moving a "
                          f"stack comes with PLAN 6.3"]
        return member, []
    if "member" in placement:
        member = members.get(placement["member"])
        if member is None:
            return None, [f"spec.placement.member: no member {placement['member']!r}"]
        candidates = [member]
    else:
        candidates = [m for m in members.values() if placement["group"] in (m.get("groups") or [])]
        if not candidates:
            return None, [f"spec.placement.group: no member is in group {placement['group']!r}"]
    online = [m for m in candidates if m.get("status") == "Online"]
    if not online:
        return None, [f"no member of {[m['server_name'] for m in candidates]} is Online"]
    if len(online) == 1:
        return online[0], []
    if not cluster.stack_pool:
        return None, ["the cluster has no stack pool, so members cannot be compared"]
    free = {m["server_name"]: _free(incus, cluster.stack_pool, m["server_name"]) for m in online}
    unknown = sorted(name for name, value in free.items() if value is None)
    if unknown:
        return None, [f"free capacity on pool {cluster.stack_pool} is unknown on "
                      f"{', '.join(unknown)}; a member cannot be chosen on an unknown"]
    best = max(online, key=lambda m: (free[m["server_name"]], m["server_name"]))
    return best, []


def facts(incus, cluster, stack, manifest: dict) -> Facts:
    """Where the stack lives, or would: its member (chosen now when no apply recorded one), the
    stack pool and network. Raises PlanRefused when any of them cannot hold it."""
    problems = []
    member, refused = _choose_member(incus, cluster, stack, manifest["spec"]["placement"])
    problems += refused
    if not cluster.stack_pool:
        problems.append("the cluster has no stack pool (PUT /api/v1/cluster/settings)")
    if not cluster.stack_network:
        problems.append("the cluster has no stack network (PUT /api/v1/cluster/settings)")
    if member is None or problems:
        raise PlanRefused(problems)
    name = member["server_name"]
    try:
        scope = incus.scope(manifest["metadata"]["project"], target=name)
    except ScopeError as error:
        raise PlanRefused([f"metadata.project: {error}"]) from None
    try:
        network = incus.network(scope, cluster.stack_network)
    except NotFound:
        raise PlanRefused([f"the stack network {cluster.stack_network!r} does not exist in "
                           f"project {manifest['metadata']['project']}"]) from None
    if network.data.get("type") != "bridge" or not network.data.get("managed"):
        problems.append(f"the stack network {cluster.stack_network} is not a managed bridge")
    pools = {p["name"]: p for p in incus.pools()}
    wanted = {cluster.stack_pool} | {v.get("pool") or cluster.stack_pool
                                     for v in (manifest["spec"].get("volumes") or {}).values()}
    for pool in sorted(wanted):
        if pool not in pools:
            problems.append(f"pool {pool!r} does not exist")
        elif name not in (pools[pool].get("locations") or [name]):
            problems.append(f"pool {pool!r} is not on member {name}")
    if problems:
        raise PlanRefused(problems)
    return Facts(member=name, member_address=member_address(member),
                  dns_domain=network.config.get("dns.domain") or DEFAULT_DNS_DOMAIN,
                  pool=cluster.stack_pool, network=cluster.stack_network,
                  subnet=network.config.get("ipv4.address"), scope=scope)


# -- rendering ----------------------------------------------------------------------------------

def image_source(image: dict) -> dict:
    if "oci" in image:
        registry, _, alias = image["oci"].partition("/")
        return {"type": "image", "protocol": "oci",
                "server": OCI_SERVERS.get(registry, f"https://{registry}"), "alias": alias}
    return {"type": "image", "protocol": "simplestreams", "server": INCUS_IMAGES,
            "alias": image["incus"].removeprefix("images:")}


def _image_label(image: dict) -> str:
    return image.get("oci") or image.get("incus")


def stack_values(stack_name: str, cluster, facts: Facts, manifest: dict) -> dict:
    values = {
        "stack.name": stack_name, "stack.member": facts.member,
        "stack.member_address": facts.member_address, "cluster.domain": cluster.domain,
        "cluster.ingress.http_port": cluster.ingress_http_port,
        "cluster.ingress.https_port": cluster.ingress_https_port,
    }
    for service, spec in manifest["spec"]["services"].items():
        instance = names.instance_name(stack_name, service, names.first_slot(spec))
        values[f"services.{service}.host"] = f"{instance}.{facts.dns_domain}"
    return values


def _render(text: str, values: dict, secrets_allowed: bool) -> str:
    """Secrets stay as written when they are allowed (they are rendered by the step); anywhere
    else the text renders completely."""
    return interpolation.render(text, values, None if secrets_allowed else {})


def instance_spec(stack_name: str, service_name: str, service: dict, manifest: dict,
                  facts: Facts, values: dict, pin: str | None = None) -> dict:
    resources = service["resources"]
    config = {"limits.cpu": str(resources["cpu"]), "limits.memory": resources["memory"]}
    if "processes" in resources:
        config["limits.processes"] = str(resources["processes"])
    for key, value in (service.get("env") or {}).items():
        text = f"${{secret:{value['secret']}}}" if isinstance(value, dict) else value
        config[f"environment.{key}"] = _render(text, values, True)
    incus = service.get("incus") or {}
    for key, value in (incus.get("config") or {}).items():
        config[key] = _render(value, values, False)

    devices = {
        "root": {"type": "disk", "path": "/", "pool": facts.pool, "size": resources["disk"]},
        "eth0": {"type": "nic", "name": "eth0", "network": facts.network},
    }
    if pin:
        devices["eth0"]["ipv4.address"] = pin       # asked for by ${services.<name>.ipv4}
    volumes = manifest["spec"].get("volumes") or {}
    for mount in service.get("mounts") or []:
        device = {"type": "disk", "pool": volumes[mount["volume"]].get("pool") or facts.pool,
                  "source": names.volume_name(stack_name, mount["volume"]),
                  "path": mount["path"]}
        if mount.get("readonly"):
            device["readonly"] = "true"
        devices[f"{names.VOLUME_DEVICE_PREFIX}{mount['volume']}"] = device
    for device, options in (incus.get("devices") or {}).items():
        devices[device] = {k: _render(v, values, False) for k, v in options.items()}
    if service.get("gpu"):
        devices["gpu"] = gpus.device(service["gpu"])
    return {
        "source": image_source(service["image"]),
        "type": "virtual-machine" if service.get("type") == "vm" else "container",
        "config": config, "devices": devices, "profiles": [],
    }


def rendered_files(service: dict, values: dict) -> list[dict]:
    return [{"path": f["path"], "mode": f["mode"], "uid": f["uid"], "gid": f["gid"],
             "content": _render(f["content"], values, True)} for f in service["files"]]


def service_order(services: dict) -> list[str]:
    """Services that others name (`${services.db.host}`) come first, so they are ready before
    the ones that use them start. A cycle falls back to the declared names' order."""
    needs = {}
    for name, service in services.items():
        texts = [v for v in (service.get("env") or {}).values() if isinstance(v, str)]
        texts += [f["content"] for f in service.get("files") or []]
        needs[name] = {n for t in texts for n in interpolation.service_names(t)} - {name}
    order, placed = [], set()
    while len(order) < len(services):
        ready = sorted(n for n in services if n not in placed and needs[n] <= placed)
        if not ready:
            ready = sorted(n for n in services if n not in placed)[:1]
        order.append(ready[0])
        placed.add(ready[0])
    return order


@dataclass
class Cycle:
    """Stopping some of a stack's instances and starting them again, for work done on their
    volumes while they are down."""
    stops: list[dict] = field(default_factory=list)         # reverse of the order of start
    starts: list[dict] = field(default_factory=list)        # each start, then its ready probe
    services: list[dict] = field(default_factory=list)      # what a plan shows of each
    problems: list[str] = field(default_factory=list)


def service_cycle(incus, cluster, site: Facts, manifest: dict, owned: list[dict],
                  cycled: set[str], restart: frozenset[str] = frozenset()) -> Cycle:
    """The actions that stop the instances named in `cycled` and start them again, in the order
    an apply starts them. Only an instance that runs is stopped, and only one this stopped is
    started. `restart` names those an earlier run of the same work stopped: they are started
    when they are not running, and probed again either way."""
    services = manifest["spec"]["services"]
    order = {name: position for position, name in enumerate(service_order(services))}
    values = stack_values(manifest["metadata"]["name"], cluster, site, manifest)
    values.update({f"services.{o['service']}.ipv4": o["ipv4"] for o in owned
                   if o["kind"] == names.INSTANCE and o["ipv4"]})
    cycle = Cycle()
    for obj in sorted((o for o in owned if o["kind"] == names.INSTANCE
                       and (o["name"] in cycled or o["name"] in restart)),
                      key=lambda o: (order.get(o["service"], len(order)), o["name"])):
        label = obj["service"] or obj["name"]
        base = {"project": obj["project"], "member": obj["member"], "name": obj["name"],
                "service": obj["service"], "slot": obj["slot"]}
        owed = obj["name"] in restart
        stop = obj["name"] in cycled and obj["status"] == "Running"
        start = stop or (owed and obj["status"] != "Running")
        ready = ((services.get(obj["service"]) or {}).get("probes") or {}).get("ready")
        probe = None
        if stop:
            cycle.stops.insert(0, planned("stop-instance", obj["name"], f"- {label}: stop", base))
        if start:
            cycle.starts.append(planned("start-instance", obj["name"], f"  {label}: start", base))
        if (start or owed) and ready:
            try:
                action, problem = ready_action(incus, site, label, ready, base, values)
            except interpolation.InterpolationError as error:
                action, problem = None, f"spec.services.{label}.probes.ready: {error}"
            if action:
                cycle.starts.append(action)
                probe = next(iter(action["params"]["probe"]))
            if problem:
                cycle.problems.append(problem)
        cycle.services.append({"service": label, "instance": obj["name"],
                               "status": obj["status"], "stop": stop, "start": start,
                               "probe": probe})
    return cycle


# -- plans --------------------------------------------------------------------------------------

def capacity(incus, member: str, bookings: dict[str, int],
             known: dict[str, int | None] | None = None) -> list[str]:
    """Why these bookings do not fit. `known` is `free_space` already read for the member."""
    problems = []
    for pool, amount in sorted(bookings.items()):
        if amount <= 0:
            continue
        free = _free(incus, pool, member) if known is None else known.get(pool)
        if free is None:
            problems.append(f"free capacity on pool {pool} ({member}) is unknown; "
                            f"a plan is never built on an unknown")
        elif amount > free:
            problems.append(f"pool {pool} on {member} has {free // 2**20} MiB free; this "
                            f"plan books {amount // 2**20} MiB")
    return problems


def _is_current(stack, revision, made_from: str | None) -> bool:
    """Whether an instance made from revision `made_from` is what `revision` asks for: the same
    revision, or one that differs only in what no instance is made from. Its key keeps the
    number it was made from."""
    if made_from == str(revision.number):
        return True
    # Compared as text: the key is a string that anybody with access to Incus may have edited.
    before = db.session.execute(db.select(StackRevision.normalized).filter(
        StackRevision.stack_id == stack.id,
        db.cast(StackRevision.number, db.String) == made_from)).scalar_one_or_none()
    return before is not None and built(before) == built(revision.normalized)


def plan_apply(incus, cluster, stack, revision, secrets_set: set[str]) -> PlanResult:
    manifest = revision.normalized
    stack_name = manifest["metadata"]["name"]
    project = manifest["metadata"]["project"]
    try:
        site = facts(incus, cluster, stack, manifest)
        listed = everything(incus)
        owned, conflicts = observe(incus, stack.id, names.derived(manifest), listed)
        pins, pin_problems = _pins(incus, manifest, site, owned, listed[0])
    except (IncusError, IncusUnreachable) as error:
        raise PlanRefused([f"Incus could not be read: {error}"]) from None
    problems = list(conflicts) + pin_problems

    spec = manifest["spec"]
    secrets = spec.get("secrets") or {}
    missing = sorted(n for n in secrets if n not in secrets_set)
    if missing:
        problems.append(f"secret(s) without a value: {', '.join(missing)} (corral secret set)")

    values = stack_values(stack_name, cluster, site, manifest)
    values.update({f"services.{service}.ipv4": address for service, address in pins.items()})
    # A volume a restore imported and did not put in place is nobody's work but that restore's.
    for restore in sorted({o["restore"] for o in owned
                           if o["kind"] == names.VOLUME and o["restore"]}):
        problems.append(f"restore {restore} did not finish: continue it or delete what it left "
                        f"(the stack's page), then plan again")
    owned_volumes = {o["volume"]: o for o in owned
                     if o["kind"] == names.VOLUME and not o["restore"]}
    owned_instances = {o["service"]: o for o in owned if o["kind"] == names.INSTANCE}
    new = {n: s for n, s in spec["services"].items() if n not in owned_instances}
    gpu_problems, gpu_observed = _gpus(incus, stack, new, site, listed[0])
    problems += gpu_problems
    for obj in owned:
        if obj["project"] != project or obj["member"] not in (site.member, None):
            problems.append(f"{obj['kind']} {obj['project']}/{obj['name']} is on "
                            f"{obj['member']}, not {project} on {site.member}")

    actions, bookings, notes = [], {}, []
    for volume_name in sorted(spec.get("volumes") or {}):
        volume = spec["volumes"][volume_name]
        pool = volume.get("pool") or site.pool
        target = names.volume_name(stack_name, volume_name)
        found = owned_volumes.pop(volume_name, None)
        if found is not None:
            if found["size"] != volume["size"] or found["pool"] != pool:
                problems.append(f"volume {target} exists with a different size or pool; "
                                f"changing a volume comes with PLAN phase 3")
            continue
        bookings[pool] = bookings.get(pool, 0) + parse_size(volume["size"])
        actions.append(planned("create-volume", target,
                               f"+ volume {volume_name}  {volume['size']} on {pool}",
                               {"project": project, "member": site.member, "pool": pool,
                                "name": target, "volume": volume_name, "size": volume["size"]}))
    for leftover in owned_volumes.values():
        problems.append(f"volume {leftover['name']} is not in the manifest; removing a volume "
                        f"comes with PLAN phase 3")

    for service_name in service_order(spec["services"]):
        service = spec["services"][service_name]
        slot = names.first_slot(service)
        target = names.instance_name(stack_name, service_name, slot)
        base = {"project": project, "member": site.member, "name": target,
                "service": service_name, "slot": slot}
        found = owned_instances.pop(service_name, None)
        needs_start = True
        if found is not None:
            if not _is_current(stack, revision, found["revision"]):
                problems.append(f"instance {found['name']} was made from revision "
                                f"{found['revision']}; updating it comes with PLAN phase 3")
                continue
            needs_start = found["status"] != "Running"
            if needs_start and service.get("files"):
                # An interrupted apply may have stopped between the create and the files:
                # write them again (an overwrite converges).
                try:
                    files = rendered_files(service, values)
                except interpolation.InterpolationError as error:
                    problems.append(f"spec.services.{service_name}.files: {error}")
                    continue
                actions.append(planned("write-files", target,
                                       f"  {service_name}: write {len(files)} file(s)",
                                       {**base, "files": files}))
        else:
            try:
                spec_ = instance_spec(stack_name, service_name, service, manifest, site, values,
                                      pins.get(service_name))
            except interpolation.InterpolationError as error:
                problems.append(f"spec.services.{service_name}: {error}")
                continue
            disk = service["resources"]["disk"]
            bookings[site.pool] = bookings.get(site.pool, 0) + parse_size(disk)
            label = _image_label(service["image"])
            actions.append(planned(
                "create-instance", target,
                f"+ {service_name}  {label}, {service['resources']['cpu']} CPU, "
                f"{service['resources']['memory']}, disk {disk}"
                + (f", GPU {service['gpu']['type']} {service['gpu']['pci']}"
                   if service.get("gpu") else ""),
                {**base, **spec_}))
            if service.get("files"):
                try:
                    files = rendered_files(service, values)
                except interpolation.InterpolationError as error:
                    problems.append(f"spec.services.{service_name}.files: {error}")
                    continue
                actions.append(planned("write-files", target,
                                       f"  {service_name}: write {len(files)} file(s)",
                                       {**base, "files": files}))
        if needs_start:
            actions.append(planned("start-instance", target, f"  {service_name}: start", base))
        ready = (service.get("probes") or {}).get("ready")
        if ready and (needs_start or not evidence.proven(stack.id, "probe-ready", target)):
            action, problem = ready_action(incus, site, service_name, ready, base, values)
            actions.append(action)
            if problem:
                problems.append(problem)
        if (service.get("probes") or {}).get("live"):
            notes.append(f"{service_name}: live probes are not run yet (PLAN 5.4)")
    for leftover in owned_instances.values():
        problems.append(f"instance {leftover['name']} is not in the manifest; removing a "
                        f"service comes with PLAN phase 3")

    try:
        routed = plan_routes(incus, cluster, stack, manifest, values, site.member,
                             site.member_address)
    except (IncusError, IncusUnreachable) as error:
        raise PlanRefused([f"the ingress could not be read: {error}"]) from None
    problems += routed.problems
    for action in routed.actions:
        actions.append(planned(action["action"], action["target"], action["summary"],
                               action["params"], action.get("timeout")))
    notes += routed.notes
    backup_problems, backup_notes = declared.plan(stack, manifest)
    problems += backup_problems
    notes += backup_notes
    problems += capacity(incus, site.member, bookings)
    if problems:
        raise PlanRefused(problems)
    document = {
        "kind": "apply", "stack": stack_name, "project": project, "member": site.member,
        "revision": revision.number, "from_revision": stack.applied_revision,
        "actions": actions, "notes": notes, "routes": routed.hosts,
        "books": {pool: amount for pool, amount in sorted(bookings.items())},
    }
    # Only a plan with a GPU hashes its holders, so the plans made before ADR 0018 still match.
    observed = [snapshot(owned), routed.observed] + ([gpu_observed] if gpu_observed else [])
    return PlanResult(document, plan_hash(document, observed,
                                          revision.digest, sorted(secrets_set)), site.member)


def ready_action(incus, facts: Facts, service_name: str, ready: dict, base: dict,
                 values: dict, via: dict | None = None) -> tuple[dict, str | None]:
    """(the probe-ready action, a problem). An `http` or `tcp` probe also says where it runs from
    when that is not corral's own host (domains/stacks/vantage.py). `via` says it instead of
    having it chosen."""
    probe = {k: v for k, v in ready.items() if k in ("http", "tcp", "exec")}
    kind = next(iter(probe))
    params, problem = {**base, "probe": probe}, None
    if kind == "exec":
        probe["exec"] = [_render(a, values, False) for a in probe["exec"]]
    else:
        refused = None
        if via is None:
            via, refused = vantage.choose(incus, facts.member, facts.member_address)
        if via:
            params["via"] = via
        if refused:
            problem = (f"spec.services.{service_name}.probes.ready: a {kind} probe on "
                       f"{facts.member} runs from its ingress: {refused}")
    return planned("probe-ready", base["name"],
                   f"  {service_name}: wait for ready ({kind}, {ready['timeout']})",
                   params, seconds(ready["timeout"])), problem


def _gpus(incus, stack, services: dict, facts: Facts,
          instances: list[dict]) -> tuple[list[str], list]:
    """(problems, what was observed) for the GPUs of the services about to be created (ADR
    0018). Each one checked is booked before the next, so two services cannot take one card
    whole."""
    wanted = {name: s["gpu"] for name, s in sorted(services.items()) if s.get("gpu")}
    if not wanted:
        return [], []
    try:
        found = gpus.cards(incus.resources(incus.member_scope(facts.member)))
    except (IncusError, IncusUnreachable) as error:
        return [f"the GPUs of {facts.member} could not be read ({error}); a plan is never "
                f"built on an unknown"], []
    held = gpus.holders(instances, facts.member, skip_stack=stack.id)
    observed = gpus.observed(held, {g["pci"] for g in wanted.values()})
    problems = []
    for name, gpu in wanted.items():
        kind = services[name].get("type") or "container"
        problems += gpus.problems(gpu, kind, found, held, where=f"spec.services.{name}.gpu")
        held.append({"instance": f"(this stack) {name}", "kind": kind, "device": "gpu",
                     "type": gpu["type"], "pci": gpu["pci"], "mdev": gpu.get("mdev"),
                     "running": False})
    return problems, [observed, [[c["pci"], c["render"], c["sriov"], c["mdev"]] for c in found]]


def _pins(incus, manifest: dict, facts: Facts, owned: list[dict],
          instances: list[dict]) -> tuple[dict, list[str]]:
    """service -> pinned address, read back from an existing instance or picked now."""
    wanted = addresses.pinned_services(manifest)
    if not wanted:
        return {}, []
    pins, problems, missing = {}, [], []
    existing = {o["service"]: o for o in owned if o["kind"] == names.INSTANCE}
    for service in sorted(wanted):
        found = existing.get(service)
        if found is None:
            missing.append(service)
        elif found["ipv4"]:
            pins[service] = found["ipv4"]
        else:
            problems.append(f"instance {found['name']} has no pinned address; pinning one on an "
                            f"existing instance comes with PLAN phase 3")
    if missing:
        if not facts.subnet or facts.subnet == "none":
            return pins, problems + [f"the stack network {facts.network} has no IPv4 subnet to "
                                     f"pin an address in"]
        taken = addresses.used(incus.network_leases(facts.scope, facts.network), instances)
        try:
            picked = addresses.allocate(facts.subnet, taken, len(missing))
        except ValueError as error:
            return pins, problems + [str(error)]
        pins.update(zip(missing, picked, strict=True))
    return pins, problems


def plan_delete(incus, stack, notes: list[str], first: list[dict],
                last_backup: dict) -> PlanResult:
    """`first`: the steps before anything is destroyed. What becomes of the data
    (domains/stacks/deletion.py) is part of what the hash covers."""
    try:
        owned = owned_objects(incus, stack.id)
        served = routes_still_served(incus, stack)
        removals, routed = plan_route_removal(incus, stack)
    except (IncusError, IncusUnreachable) as error:
        raise PlanRefused([f"Incus could not be read: {error}"]) from None
    if served:
        raise PlanRefused([f"the ingress still serves routes of other stacks: "
                           f"{', '.join(served)}; remove them first"])
    actions = first + [planned(a["action"], a["target"], a["summary"], a["params"])
                       for a in removals]
    for obj in (o for o in owned if o["kind"] == names.INSTANCE):
        params = {"project": obj["project"], "member": obj["member"], "name": obj["name"],
                  "service": obj["service"], "slot": obj["slot"]}
        # Planned for a stopped one too: the last backup may take hours, and it may start.
        actions.append(planned("stop-instance", obj["name"],
                               f"- {obj['service'] or obj['name']}: stop", params))
        actions.append(planned("delete-instance", obj["name"],
                               f"- {obj['service'] or obj['name']}: delete instance "
                               f"{obj['name']}", params))
    for obj in (o for o in owned if o["kind"] == names.VOLUME):
        actions.append(planned("delete-volume", obj["name"],
                               f"- volume {obj['volume'] or obj['name']}: delete "
                               f"{obj['name']} ({obj['size']}, its data is lost)",
                               {"project": obj["project"], "member": obj["member"],
                                "pool": obj["pool"], "name": obj["name"],
                                "volume": obj["volume"]}))
    actions.append(planned("verify-released", stack.name,
                           "  check that nothing carries the stack's key", {}))
    document = {"kind": "delete", "stack": stack.name, "project": stack.project,
                "member": stack.member, "revision": None, "from_revision": stack.applied_revision,
                "actions": actions, "notes": notes, "books": {}, "last_backup": last_backup}
    return PlanResult(document, plan_hash(document, [snapshot(owned), routed], None, []),
                      stack.member or "")
