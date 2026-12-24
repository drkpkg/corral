"""
The route part of a stack's plan (ADR 0007). Each route is a file in the ingress instance of the
stack's member; the plan reads the files there and plans only what differs:

- `write-route` for a route whose file is missing or says something else, then `check-route`;
- `check-route` alone for a route in place whose last check did not pass;
- `remove-route` for a file this stack owns that no route asks for any more.

A host routed by another stack, in the ingress or in another stack's latest revision, is refused.
The ingress must be enabled on the member and running, and the cluster must state its TLS mode.
"""

import hashlib
from dataclasses import dataclass, field

from domains.ingress import routes
from domains.ingress.template import ROLE, SERVICE, stack_name
from domains.operations import evidence
from domains.stacks import interpolation, names
from domains.stacks.models import Stack, StackRevision
from infrastructure.database import db
from infrastructure.incus.ownership import STACK_KEY

CHECK_TIMEOUT = 60


@dataclass
class RoutePlan:
    actions: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    problems: list = field(default_factory=list)
    observed: list = field(default_factory=list)
    hosts: list = field(default_factory=list)


@dataclass
class Ingress:
    stack: Stack
    instance: str
    scope: object
    running: bool
    files: dict          # host -> (owner, content)


def ingress_stack(member: str) -> Stack | None:
    """The member's ingress stack, applied or not (its member is recorded by its first apply,
    so it is found by the name the member derives)."""
    return db.session.execute(db.select(Stack).filter(
        Stack.role == ROLE, Stack.name == stack_name(member),
        Stack.status != "deleted")).scalars().first()


def read_ingress(incus, member: str) -> Ingress | None:
    """The member's ingress as Incus holds it, with every route file in it. None when no
    ingress stack is enabled on the member or its instance does not exist."""
    stack = ingress_stack(member)
    if stack is None:
        return None
    scope = incus.scope(stack.project, target=member)
    instance = names.instance_name(stack.name, SERVICE)
    found = incus.find_instance(scope, instance)
    if found is None or found.config.get(STACK_KEY) != stack.id:
        return None
    files = {}
    for entry in incus.read_file(scope, instance, routes.DIRECTORY) or []:
        if routes.is_route_file(entry):
            host = entry[len(routes.PREFIX):-len(routes.SUFFIX)]
            content = incus.read_file(scope, instance, f"{routes.DIRECTORY}/{entry}") or b""
            files[host] = (routes.owner_of(content), content.decode(errors="replace"))
    return Ingress(stack, instance, scope, found.data.get("status") == "Running", files)


def usable_ingress(incus, member: str) -> tuple[Ingress | None, str | None]:
    """(the member's ingress, None) when it can be used now, or (None, why it cannot)."""
    enabled = ingress_stack(member)
    if enabled is None:
        return None, f"enable the ingress first (corral ingress enable {member})"
    if enabled.status != "active":
        return None, f"the ingress on {member} is {enabled.status}; apply its plan first"
    ingress = read_ingress(incus, member)
    if ingress is None:
        return None, f"the ingress on {member} has no instance in Incus"
    if not ingress.running:
        return None, f"the ingress instance {ingress.instance} is not running"
    return ingress, None


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _hosts_of_other_stacks(stack_id: str, values: dict) -> dict:
    """host -> stack name, for every other live stack's latest revision."""
    taken = {}
    stacks = db.session.execute(db.select(Stack).filter(Stack.status != "deleted")).scalars()
    for other in stacks:
        if other.id == stack_id or not other.latest_revision:
            continue
        revision = db.session.execute(db.select(StackRevision).filter_by(
            stack_id=other.id, number=other.latest_revision)).scalar_one()
        for service in revision.normalized["spec"]["services"].values():
            for route in service.get("routes") or []:
                try:
                    host = interpolation.render(route["host"], {**values,
                                                                "stack.name": other.name}, {})
                except interpolation.InterpolationError:
                    continue
                taken[host] = other.name
    return taken


def plan_routes(incus, cluster, stack, manifest: dict, values: dict, member: str,
                member_address: str) -> RoutePlan:
    result = RoutePlan()
    if stack.role == ROLE:
        return result
    wanted = []
    for service_name, service in manifest["spec"]["services"].items():
        for index, route in enumerate(service.get("routes") or []):
            path = f"spec.services.{service_name}.routes.{index}.host"
            try:
                host = interpolation.render(route["host"], values, {})
            except interpolation.InterpolationError as error:
                result.problems.append(f"{path}: {error}")
                continue
            if not routes.HOSTNAME.match(host):
                result.problems.append(f"{path}: {host!r} is not a host name")
                continue
            target = values[f"services.{service_name}.host"]
            wanted.append((host, service_name, target, route["port"]))
    seen = set()
    for host, *_ in wanted:
        if host in seen:
            result.problems.append(f"the host {host} is routed twice in this stack")
        seen.add(host)

    if wanted:
        ingress, unusable = usable_ingress(incus, member)
    else:
        ingress, unusable = read_ingress(incus, member), None
    if not wanted and (ingress is None or not any(owner == stack.id
                                                  for owner, _ in ingress.files.values())):
        return result
    if wanted:
        if not cluster.ingress_tls:
            result.problems.append("the cluster does not state its ingress TLS mode yet "
                                   "(Ajustes, or PUT /api/v1/cluster/settings)")
        if unusable:
            result.problems.append(f"routes need the ingress on member {member}: {unusable}")
    taken = _hosts_of_other_stacks(stack.id, values)
    for host, *_ in wanted:
        if host in taken:
            result.problems.append(f"the host {host} is routed by stack {taken[host]}")
    if result.problems:
        return result

    tls = cluster.ingress_tls
    base = {"project": ingress.stack.project, "member": member, "name": ingress.instance,
            "ingress_stack": ingress.stack.id}
    desired = {}
    for host, service_name, target, port in wanted:
        owner, current = ingress.files.get(host, (None, None))
        if current is not None and owner != stack.id:
            holder = f"stack {owner}" if owner else "nobody (written by hand)"
            result.problems.append(f"{routes.file_path(host)} in the ingress belongs to {holder}")
            continue
        content = routes.render(stack_id=stack.id, stack_name=stack.name, host=host,
                                target=target, port=port, tls=tls,
                                http_port=cluster.ingress_http_port,
                                https_port=cluster.ingress_https_port)
        desired[host] = content
        address = routes.url(host, cluster.ingress_https_port)
        result.hosts.append({"host": host, "url": address, "service": service_name})
        result.notes.append(f"DNS (manual): {host} → {member_address}, then {address}")
        if current != content:
            result.actions.append({
                "action": "write-route", "target": ingress.instance,
                "summary": f"+ route {host} → {service_name}:{port}",
                "params": {**base, "host": host, "path": routes.file_path(host),
                           "content": content}})
        if current != content or not evidence.proven(stack.id, "check-route", ingress.instance,
                                                     host=host):
            result.actions.append({
                "action": "check-route", "target": ingress.instance,
                "summary": f"  route {host}: check {address}",
                "params": {"host": host, "address": member_address,
                           "https_port": cluster.ingress_https_port,
                           "http_port": cluster.ingress_http_port},
                "timeout": CHECK_TIMEOUT})
    for host, (owner, _) in sorted(ingress.files.items()):
        if owner == stack.id and host not in desired:
            result.actions.append({
                "action": "remove-route", "target": ingress.instance,
                "summary": f"- route {host}",
                "params": {**base, "host": host, "path": routes.file_path(host)}})
    result.observed = sorted([host, owner, _digest(content)]
                             for host, (owner, content) in ingress.files.items()
                             if owner == stack.id or host in desired)
    return result


def plan_route_removal(incus, stack) -> tuple[list, list]:
    """(remove-route actions, observed) for every route file the stack owns, before a delete.
    A stopped ingress still has its files read and removed; it reads what is left on start."""
    if not stack.member or stack.role == ROLE:
        return [], []
    ingress = read_ingress(incus, stack.member)
    if ingress is None:
        return [], []
    base = {"project": ingress.stack.project, "member": stack.member, "name": ingress.instance,
            "ingress_stack": ingress.stack.id}
    actions, observed = [], []
    for host, (owner, content) in sorted(ingress.files.items()):
        if owner == stack.id:
            actions.append({"action": "remove-route", "target": ingress.instance,
                            "summary": f"- route {host}",
                            "params": {**base, "host": host, "path": routes.file_path(host)}})
            observed.append([host, owner, _digest(content)])
    return actions, observed


def routes_still_served(incus, stack) -> list[str]:
    """For an ingress stack: the hosts other stacks still route through it."""
    if stack.role != ROLE or not stack.member:
        return []
    ingress = read_ingress(incus, stack.member)
    return sorted(ingress.files) if ingress else []
