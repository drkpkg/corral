"""
What the cluster looks like right now: members and quorum, pools, and every project's instances
and volumes. Read live from Incus on every call; nothing here is cached or stored.

Anything that could not be read is `unknown` with a reason, never zero or empty (ADR 0005).
"""

from collections.abc import Callable

from domains.cluster.capacity import pool_capacity
from domains.cluster.quorum import quorum
from infrastructure.incus import IncusError, IncusUnreachable
from infrastructure.incus.ownership import COPY_KEY, STACK_KEY


def unknown(error: Exception) -> dict:
    return {"status": "unknown", "reason": str(error)}


def members(incus) -> dict:
    try:
        listed = incus.members()
    except (IncusError, IncusUnreachable) as error:
        return {"status": "unknown", "reason": str(error), "members": None, "quorum": None}
    return {
        "status": "ok",
        "members": [{"name": m.get("server_name"), "url": m.get("url"),
                     "roles": m.get("roles") or [], "status": m.get("status"),
                     "message": m.get("message"), "groups": m.get("groups") or [],
                     "architecture": m.get("architecture")} for m in listed],
        "quorum": quorum(listed),
    }


def _owner(config: dict) -> str | None:
    return (config or {}).get(STACK_KEY)


def _networks_of(instance: dict) -> list[str]:
    """The networks an instance's NICs join: a managed network by name, or the host interface a
    macvlan or physical NIC takes (`parent`). Profiles included (`expanded_devices`)."""
    devices = instance.get("expanded_devices") or instance.get("devices") or {}
    return sorted({d.get("network") or d.get("parent") for d in devices.values()
                   if d.get("type") == "nic" and (d.get("network") or d.get("parent"))})


def _copied(config: dict) -> str | None:
    return (config or {}).get(COPY_KEY)


def inventory(incus, stack_names: Callable[[set[str]], dict[str, str]] = lambda ids: {}) -> dict:
    """Every instance and custom volume in every project, and the managed networks. Those
    without `user.corral.stack` are unmanaged (ADR 0012): shown, counted, never written.
    `copy_of` is the stack that a temporary copy was made from (ADR 0020): its own `stack` is no
    stack's. `stack_names` gives the names of some stacks by their ids."""
    try:
        everything = incus.all_projects()
        instances = incus.list_instances(everything)
        pools = incus.pools()
        volumes = []
        for pool in pools:
            for volume in incus.list_volumes(everything, pool["name"]):
                if volume.get("type") == "custom":
                    volumes.append({**volume, "pool": pool["name"]})
        # The default project's: a project without `features.networks` shares them.
        networks = [n for n in incus.networks(incus.scope("default")) if n.get("managed")]
    except (IncusError, IncusUnreachable) as error:
        return {"status": "unknown", "reason": str(error), "instances": None, "volumes": None,
                "networks": None}
    copied = {_copied(obj.get("config")) for obj in (*instances, *volumes)} - {None}
    named = stack_names(copied) if copied else {}

    def copy_of(obj: dict) -> dict | None:
        original = _copied(obj.get("config"))
        return original and {"id": original, "name": named.get(original)}
    return {
        "status": "ok",
        "networks": [{"name": n.get("name"), "type": n.get("type"), "managed": True,
                      "ipv4": (n.get("config") or {}).get("ipv4.address")} for n in networks],
        "instances": [{
            "project": i.get("project"), "name": i.get("name"), "member": i.get("location"),
            "type": i.get("type"), "status": i.get("status"),
            "image": (i.get("config") or {}).get("image.description"),
            "limits": {k: v for k, v in (i.get("config") or {}).items()
                       if k.startswith("limits.")},
            "stack": _owner(i.get("config")), "managed": _owner(i.get("config")) is not None,
            "copy_of": copy_of(i),
            "networks": _networks_of(i),
        } for i in instances],
        "volumes": [{
            "project": v.get("project"), "pool": v["pool"], "name": v.get("name"),
            "member": v.get("location"), "size": (v.get("config") or {}).get("size"),
            "used_by": v.get("used_by") or [],
            "stack": _owner(v.get("config")), "managed": _owner(v.get("config")) is not None,
            "copy_of": copy_of(v),
        } for v in volumes],
    }


def pools(incus) -> dict:
    """Booked against real capacity for every pool on every member that holds it."""
    try:
        everything = incus.all_projects()
        listed = incus.pools()
        managed_instances = {(i.get("project"), i.get("name"))
                             for i in incus.list_instances(everything) if _owner(i.get("config"))}
    except (IncusError, IncusUnreachable) as error:
        return {"status": "unknown", "reason": str(error), "pools": None}

    scopes: dict = {}

    def project_scope(project, member):
        if (project, member) not in scopes:
            scopes[(project, member)] = incus.scope(project, target=member)
        return scopes[(project, member)]

    result = []
    for pool in listed:
        name = pool["name"]
        try:
            all_volumes = incus.list_volumes(everything, name)
        except (IncusError, IncusUnreachable) as error:
            result.append({"pool": name, "status": "unknown", "reason": str(error)})
            continue
        for member in pool.get("locations") or []:
            try:
                scope = incus.member_scope(member)
                resource = incus.pool(scope, name)
                resources = incus.pool_resources(scope, name).get("space")
            except (IncusError, IncusUnreachable) as error:
                result.append({"pool": name, "member": member, "status": "unknown",
                               "reason": str(error)})
                continue
            volumes, managed = [], set()
            for volume in all_volumes:
                if volume.get("location") not in (member, "", None):
                    continue
                entry = dict(volume)
                key = (volume.get("project"), volume.get("type"), volume.get("name"))
                if _owner(volume.get("config")) or (
                        volume.get("type") in ("container", "virtual-machine")
                        and (key[0], key[2]) in managed_instances):
                    managed.add(key)
                if volume.get("type") != "image":
                    try:
                        entry["state"] = incus.volume_state(
                            project_scope(volume.get("project"), member), name,
                            volume.get("type"), volume.get("name"))
                    except (IncusError, IncusUnreachable) as error:
                        entry["state_error"] = str(error)
                volumes.append(entry)
            capacity = pool_capacity(pool=name, member=member, driver=resource.data["driver"],
                                     config=resource.config, resources=resources,
                                     volumes=volumes, managed=managed)
            result.append({"status": "ok", **capacity})
    return {"status": "ok", "pools": result}
