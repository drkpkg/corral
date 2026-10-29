"""
Creating an instance no stack owns (ADR 0017): what `incus launch` does, from the panel. It is
built like a stack's instance (ADR 0014): no profile, `root` on the cluster's stack pool with a
size, `eth0` on the stack network. It carries no `user.corral.*` key, so from its first second
every action on it goes through the UNMANAGED guard, and it can be adopted later (ADR 0012).

The service fields (`type`, `image`, `resources`, `incus`, `gpu`) are the manifest's, validated
by the same schema, so an instance made here becomes a one-service stack without a second
vocabulary. A GPU is checked against the member's cards and their holders as a plan checks it
(ADR 0018).
"""


from jsonschema import Draft202012Validator

from domains.cluster import gpus
from domains.cluster.connection import incus_for, registered_cluster
from domains.instances.service import NAME, _record, _wait
from domains.stacks import manifest
from domains.stacks.planner import image_source
from infrastructure.incus import UNMANAGED, IncusError, IncusUnreachable, ScopeError
from shared.problem_details import ProblemDetailError

FIELDS = ("type", "image", "resources", "incus", "gpu")


def _service_validator() -> Draft202012Validator:
    schema = manifest.schema()
    return Draft202012Validator({"$defs": schema["$defs"], "$ref": "#/$defs/service"})


def _problems(body: dict) -> list[str]:
    problems = []
    name = body.get("name")
    if not isinstance(name, str) or not NAME.match(name):
        problems.append("name: lowercase letters, digits and '-', starting with a letter, "
                        "at most 63")
    if not isinstance(body.get("project"), str) or not body["project"]:
        problems.append("project: required")
    if not isinstance(body.get("member"), str) or not body["member"]:
        problems.append("member: required")
    service = {k: body[k] for k in FIELDS if k in body}
    for error in sorted(_service_validator().iter_errors(service), key=lambda e: e.path):
        where = "/".join(str(p) for p in error.path) or "service"
        problems.append(f"{where}: {error.message}")
    return problems


def create(body: dict, principal: str) -> dict:
    problems = _problems(body)
    if problems:
        raise ProblemDetailError(422, "Invalid instance", "; ".join(problems))
    cluster = registered_cluster()
    if not cluster.stack_pool or not cluster.stack_network:
        raise ProblemDetailError(409, "No stack pool or network",
                                 "Set the cluster's stack pool and network first (ADR 0014).")
    name, project, member = body["name"], body["project"], body["member"]
    resources = body["resources"]
    # The schema keeps `incus` off the keys and devices set here, as it does for a stack.
    advanced = body.get("incus") or {}
    config = {**(advanced.get("config") or {}),
              "limits.cpu": str(resources["cpu"]), "limits.memory": resources["memory"]}
    if "processes" in resources:
        config["limits.processes"] = str(resources["processes"])
    devices = {
        **(advanced.get("devices") or {}),
        "root": {"type": "disk", "path": "/", "pool": cluster.stack_pool,
                 "size": resources.get("disk", "8GiB")},
        "eth0": {"type": "nic", "name": "eth0", "network": cluster.stack_network},
    }
    if body.get("gpu"):
        devices["gpu"] = gpus.device(body["gpu"])
    image = body["image"]
    detail = f"{image.get('oci') or image.get('incus')} on {member}"
    with incus_for(cluster) as incus:
        try:
            scope = incus.scope(project, member)
            instances = incus.list_instances(incus.all_projects())
            taken = [i["name"] for i in instances if i.get("name") == name]
            found = (gpus.cards(incus.resources(incus.member_scope(member)))
                     if body.get("gpu") else [])
        except ScopeError as error:
            raise ProblemDetailError(422, "Invalid instance", str(error)) from None
        except (IncusError, IncusUnreachable) as error:
            raise ProblemDetailError(502, "Incus could not be read", str(error)) from None
        if taken:
            # Names are unique across projects, like a stack's derived names (CLAUDE.md).
            _record(principal, project, name, None, "create", "refused", "the name is taken")
            raise ProblemDetailError(409, "Name taken", f"An instance named {name} exists.")
        if body.get("gpu"):
            refused = gpus.problems(body["gpu"], body.get("type") or "container", found,
                                    gpus.holders(instances, member), where="gpu")
            if refused:
                _record(principal, project, name, None, "create", "refused", "; ".join(refused))
                raise ProblemDetailError(409, "GPU not available", "; ".join(refused))
        try:
            operation = incus.create_instance(
                scope, UNMANAGED, name, source=image_source(image), config=config,
                devices=devices,
                type_="virtual-machine" if body.get("type") == "vm" else "container",
                start=bool(body.get("start", True)), profiles=[])
            outcome, message = _wait(incus, operation, f"create {name}")
        except (IncusError, IncusUnreachable) as error:
            outcome, message = "failed", str(error)
    _record(principal, project, name, None, "create", outcome, message, detail)
    return {"action": "create", "outcome": outcome, "message": message,
            "project": project, "name": name}
