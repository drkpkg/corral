"""Enabling a member's ingress (ADR 0007): its stack is stored from the template and planned. The
plan is read and applied like any other; nothing is applied here."""

from domains.cluster.connection import incus_for, registered_cluster
from domains.ingress import template
from domains.ingress.plan import read_ingress
from domains.stacks import service as stacks
from domains.stacks.models import Plan
from infrastructure.incus import IncusError, IncusUnreachable
from shared.problem_details import ProblemDetailError


def enable(member: str, principal: str) -> Plan:
    cluster = registered_cluster()
    try:
        with incus_for(cluster) as incus:
            known = {m.get("server_name") for m in incus.members()}
    except (IncusError, IncusUnreachable) as error:
        raise ProblemDetailError(502, "Incus could not be read", str(error)) from None
    if member not in known:
        raise ProblemDetailError(404, "No such member", f"The cluster has no member {member!r}.")
    name = template.stack_name(member)
    if name is None:
        raise ProblemDetailError(422, "Member name", f"{member!r} does not derive a stack name.")
    stacks.store_revision(name, template.manifest(member), f"the ingress of {member}",
                          principal, role=template.ROLE)
    return stacks.make_plan(name, "apply", principal)


CA_ROOT = "/data/caddy/pki/authorities/local/root.crt"


def ca_root(member: str) -> str:
    """The root certificate of the member's ingress CA (`tls internal`): public, and what every
    client installs once to trust the routes (ADR 0007)."""
    cluster = registered_cluster()
    try:
        with incus_for(cluster) as incus:
            ingress = read_ingress(incus, member)
            if ingress is None:
                raise ProblemDetailError(404, "No ingress", f"{member} has no ingress.")
            content = incus.read_file(ingress.scope, ingress.instance, CA_ROOT)
    except (IncusError, IncusUnreachable) as error:
        raise ProblemDetailError(502, "Incus could not be read", str(error)) from None
    if not isinstance(content, bytes) or b"BEGIN CERTIFICATE" not in content:
        raise ProblemDetailError(404, "No CA yet", "Caddy makes its CA with the first route.")
    return content.decode()
