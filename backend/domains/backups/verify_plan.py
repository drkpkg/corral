"""
What it takes to start a stack's temporary copy from a backup, and the steps that do it (ADR
0020, "As built: step 5"). It reads Incus and writes nothing.

Whatever is missing, or could not be read, is a reason not to begin (`Checked.problems`). It is
asked before the operation is opened, and by the plan of a delete that ends with a verification.
"""

import copy as copies
from dataclasses import dataclass, field, replace
from urllib.parse import urlsplit

from domains.backups import copying, isolation, room
from domains.backups.spool import spool
from domains.backups.verify_actions import ACTIONS, without_secrets
from domains.cluster.sizes import parse_size
from domains.ingress.template import IMAGE
from domains.stacks import names, planner, vantage
from domains.stacks.observe import everything, observe
from infrastructure.incus import IncusError, IncusUnreachable, ScopeError
from infrastructure.incus.extensions import missing


@dataclass
class Checked:
    """`problems` is empty when the copy can be made. `spool` is the room for the archives, when
    it is unknown and nothing else is in the way: the caller may accept that."""
    copied: copying.Copy
    verification: str
    site: planner.Facts | None = None
    member_port: int = 0
    problems: list[str] = field(default_factory=list)
    spool: dict | None = None


def _canaries(services: dict) -> list[str]:
    """Which canaries a copy needs, in the order they start. The second one stands for another
    service of the same copy."""
    return ["b", "a"] if len(services) > 1 else ["a"]


def _takes(checked: Checked) -> tuple[dict[str, int], int]:
    """(pool -> bytes, memory) of the copy: what its stack books, on the same member and at the
    same time."""
    spec, site = checked.copied.manifest["spec"], checked.site
    canaries = len(_canaries(spec["services"]))
    books = {site.pool: canaries * parse_size(isolation.CANARY_DISK)}
    for volume in spec["volumes"].values():
        pool = volume.get("pool") or site.pool
        books[pool] = books.get(pool, 0) + parse_size(volume["size"])
    needed = canaries * parse_size(isolation.CANARY_MEMORY)
    for service in spec["services"].values():
        books[site.pool] += parse_size(service["resources"]["disk"])
        needed += parse_size(service["resources"]["memory"])
    return books, needed


def _place(incus, checked: Checked, project: str) -> list[str]:
    """The member and the networks."""
    site, problems = checked.site, []
    member = next(m for m in incus.members() if m["server_name"] == site.member)
    if member.get("status") != "Online":
        problems.append(f"member {site.member} is {member.get('status')}")
    checked.member_port = urlsplit(member.get("url") or "").port or 0
    if not site.member_address or not checked.member_port:
        problems.append(f"the address of {site.member} is unknown, and the copy has to be shown "
                        f"not to reach it")
    if not site.subnet or site.subnet == "none":
        problems.append(f"the stacks' network {site.network} has no IPv4 address, and the copy "
                        f"has to be shown not to reach it")
    config = next((p.get("config") or {} for p in incus.projects() if p["name"] == project), {})
    # The default project always says so, and the isolated network is one of its own.
    if project != isolation.PROJECT and config.get("features.networks") == "true":
        problems.append(f"project {project} keeps networks of its own, and the isolated one is "
                        f"in project {isolation.PROJECT}")
    return problems


def _names(incus, checked: Checked) -> list[str]:
    derived = names.derived(checked.copied.manifest) | {
        (names.INSTANCE, isolation.canary_name(checked.verification, which)) for which in "ab"}
    return observe(incus, checked.verification, derived, everything(incus))[1]


def check(incus, cluster, stack, normalized: dict, verification: str, largest: int,
          accept_spool: bool) -> Checked:
    """`normalized` is the manifest the copy is made from, and `largest` the bytes of the
    largest archive it reads."""
    checked = Checked(copying.of(normalized, isolation.copy_name(verification)), verification)
    problems = checked.problems
    problems += checked.copied.problems
    lacks = missing(incus.server())
    if lacks:
        problems.append(f"Incus lacks {', '.join(lacks)}, which the isolated network needs")
    try:
        checked.site = planner.facts(incus, cluster, stack, checked.copied.manifest)
    except planner.PlanRefused as error:
        problems += error.problems
        return checked
    problems += _place(incus, checked, normalized["metadata"]["project"])
    problems += _names(incus, checked)
    problems += room.for_copy(incus, checked.site.member, *_takes(checked))
    section, unroomy, _ = spool(incus, checked.site.member, largest, accept_spool)
    if unroomy and not problems and section["free"] is None:
        checked.spool = section
    problems += unroomy
    return checked


def refused(error: IncusError | IncusUnreachable | ScopeError) -> str:
    return f"Incus could not be read: {error}"


# -- the steps ------------------------------------------------------------------------------------

def volumes(checked: Checked, backup) -> list[dict]:
    """What becomes of each volume of the copy: read from the backup, or made empty."""
    manifest, site = checked.copied.manifest, checked.site
    stored = {v["name"]: v for v in backup.volumes}
    found = []
    for name, volume in manifest["spec"]["volumes"].items():
        entry = {"name": name, "pool": volume.get("pool") or site.pool, "size": volume["size"],
                 "copy": names.volume_name(manifest["metadata"]["name"], name),
                 "restored": name in stored}
        if name in stored:
            entry |= {key: stored[name][key] for key in ("stored", "bytes", "sha256", "idmap")}
        found.append(entry)
    return found


def _step(action: str, target: str, summary: str, params: dict, timeout: int | None = None):
    return {"action": action, "target": target, "summary": summary, "params": params,
            "timeout": timeout or ACTIONS[action].timeout}


def _service(incus, checked: Checked, cluster, original: str, name: str, base: dict,
             canary: dict) -> list[dict]:
    manifest = checked.copied.manifest
    site = replace(checked.site, network=isolation.NAME)
    copy, service = manifest["metadata"]["name"], manifest["spec"]["services"][name]
    values = copying.values(planner.stack_values(copy, cluster, site, manifest), original)
    instance = names.instance_name(copy, name)
    base = {**base, "name": instance, "service": name, "slot": None}
    made = planner.instance_spec(copy, name, service, manifest, site, values)
    made["devices"]["eth0"] = isolation.nic()
    made["config"].update(isolation.LIFECYCLE)
    made["ephemeral"] = True
    steps = [_step("create-instance", instance, f"+ {name}, isolated", {**base, **made})]
    if service.get("files"):
        files = planner.rendered_files(service, values)
        steps.append(_step("write-files", instance, f"  {name}: write {len(files)} file(s)",
                           {**base, "files": files}))
    steps.append(_step("start-copy", instance, f"  {name}: ask the canary and start",
                       {**base, "canary": canary, "devices": copies.deepcopy(made["devices"]),
                        "config": without_secrets(made["config"])}))
    ready = (service.get("probes") or {}).get("ready")
    if ready:
        steps.append(planner.ready_action(incus, site, name, ready, base, values,
                                          via=vantage.PORT_FORWARD)[0])
    return steps


def steps(incus, checked: Checked, cluster, original: str, volumes: list[dict]) -> list[dict]:
    """`original` is the stack's name. Secrets stay as `${secret:...}`: a step renders them."""
    manifest, site = checked.copied.manifest, checked.site
    services = manifest["spec"]["services"]
    base = {"project": manifest["metadata"]["project"], "member": site.member}
    books, memory = _takes(checked)
    found = [_step("read-description", original, "read the description", {}),
             _step("check-room", site.member, f"look for room on {site.member}",
                   {**base, "books": books, "memory": memory})]
    for index, volume in enumerate(volumes):
        if volume["restored"]:
            found.append(_step("import-copy-volume", volume["copy"],
                               f"+ volume {volume['name']}, from the backup",
                               {**base, "index": index}))
        else:
            found.append(_step("create-volume", volume["copy"], f"+ volume {volume['name']}, empty",
                               {**base, "pool": volume["pool"], "name": volume["copy"],
                                "volume": volume["name"], "size": volume["size"]}))
    found.append(_step("prepare-isolation", isolation.NAME, "the isolated network",
                       {**base, "dns_domain": site.dns_domain, "stacks": site.subnet}))
    # The import may have taken hours, and other services may have taken the memory meanwhile.
    found.append(_step("check-room", site.member, f"look for memory on {site.member}",
                       {**base, "books": {}, "memory": memory}))
    which = _canaries(services)
    called = {w: isolation.canary_name(checked.verification, w) for w in which}
    canary = {"name": called["a"], "other": called.get("b"), "dns_domain": site.dns_domain,
              "outside": urlsplit(planner.INCUS_IMAGES).hostname,
              "member_address": site.member_address, "member_port": checked.member_port,
              "resolver": site.subnet.partition("/")[0]}
    spec = isolation.canary_spec(site.pool, planner.image_source({"oci": IMAGE}))
    for w in which:
        found.append(_step(
            "start-canary", called[w],
            "ask from inside what the copy must not reach" if w == "a"
            else "a second instance for the canary to reach",
            {**base, **copies.deepcopy(spec), "name": called[w],
             "canary": canary if w == "a" else None}))
    for name in planner.service_order(services):
        found += _service(incus, checked, cluster, original, name, base, canary)
    found.append(_step("check-isolation", called["a"], "ask the canary once more",
                       {**base, "canary": canary}))
    return found


def removal(manifest: dict, verification) -> list[dict]:
    """`manifest` is the copy's."""
    copy = manifest["metadata"]["name"]
    instances = [names.instance_name(copy, name) for name in manifest["spec"]["services"]]
    instances += [isolation.canary_name(verification.id, which) for which in "ab"]
    return [
        _step("remove-copy", copy, "remove the temporary copy",
              {"project": verification.project, "member": verification.member,
               "instances": instances,
               "volumes": [[v["pool"], v["copy"]] for v in verification.volumes]}),
        _step("verify-released", copy, "check that nothing of the copy is left", {})]
