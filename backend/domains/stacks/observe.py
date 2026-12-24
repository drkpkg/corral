"""
What Incus holds for a stack, found by its `user.corral.stack` key in every project, never by
name (ADR 0009). And who holds the names a stack would take.
"""

from domains.stacks import names
from infrastructure.incus.ownership import STACK_KEY


def _key(config: dict | None, key: str) -> str | None:
    return (config or {}).get(f"user.corral.{key}")


def everything(incus) -> tuple[list[dict], list[dict]]:
    """Every instance and every custom volume, in every project (read-only scope)."""
    scope = incus.all_projects()
    instances = incus.list_instances(scope)
    volumes = []
    for pool in incus.pools():
        for volume in incus.list_volumes(scope, pool["name"]):
            if volume.get("type") == "custom":
                volumes.append({**volume, "pool": pool["name"]})
    return instances, volumes


def pinned_address(instance: dict) -> str | None:
    """The address pinned on eth0 (`ipv4.address` on the device), if any."""
    eth0 = (instance.get("devices") or {}).get("eth0") or {}
    return eth0.get("ipv4.address") or None


def describe(kind: str, obj: dict) -> dict:
    config = obj.get("config") or {}
    return {
        "kind": kind, "project": obj.get("project") or "default", "name": obj.get("name"),
        "member": obj.get("location") or None, "pool": obj.get("pool"),
        "stack": config.get(STACK_KEY), "service": _key(config, "service"),
        "volume": _key(config, "volume"), "slot": _key(config, "slot"),
        "revision": _key(config, "revision"), "status": obj.get("status"),
        # A restore's volumes (ADR 0020): imported and not in place yet, or replaced and kept.
        "restore": _key(config, "restore"), "replaced": _key(config, "replaced"),
        "role": _key(config, "role"),
        "size": config.get("size") if kind == names.VOLUME else None,
        "ipv4": pinned_address(obj) if kind == names.INSTANCE else None,
    }


def owned_objects(incus, stack_id: str) -> list[dict]:
    instances, volumes = everything(incus)
    found = [describe(names.INSTANCE, i) for i in instances
             if (i.get("config") or {}).get(STACK_KEY) == stack_id]
    found += [describe(names.VOLUME, v) for v in volumes
              if (v.get("config") or {}).get(STACK_KEY) == stack_id]
    return sorted(found, key=lambda o: (o["kind"], o["project"], o["name"]))


def observe(incus, stack_id: str, derived: set[tuple[str, str]],
            listed: tuple[list[dict], list[dict]] | None = None) -> tuple[list[dict], list[str]]:
    """(this stack's objects, conflicts). A conflict is a derived name held, in any project, by
    an object without this stack's key: an unmanaged one or another stack's. Plan refuses it and
    never adopts it (ADR 0009, ADR 0012)."""
    instances, volumes = listed if listed is not None else everything(incus)
    owned, conflicts = [], []
    for kind, listed in ((names.INSTANCE, instances), (names.VOLUME, volumes)):
        for obj in listed:
            described = describe(kind, obj)
            if described["stack"] == stack_id and _key(obj.get("config"), "backup"):
                continue            # a backup's own copy, being sent while this plan is made
            if described["stack"] == stack_id and described["replaced"]:
                continue            # what a restore replaced and kept: no plan's business
            if described["stack"] == stack_id:
                owned.append(described)
            elif (kind, described["name"]) in derived:
                holder = (f"stack {described['stack']}" if described["stack"]
                          else "nobody (unmanaged)")
                conflicts.append(f"{kind} {described['project']}/{described['name']} already "
                                 f"exists and belongs to {holder}")
    owned.sort(key=lambda o: (o["kind"], o["project"], o["name"]))
    return owned, sorted(conflicts)


def snapshot(owned: list[dict]) -> list[list]:
    """The part of what was observed that a plan depends on, stable for hashing. No config
    values: those hold secrets."""
    return [[o["kind"], o["project"], o["name"], o["member"], o["pool"], o["service"],
             o["volume"], o["slot"], o["revision"], o["status"], o["size"], o["ipv4"]]
            for o in owned]
