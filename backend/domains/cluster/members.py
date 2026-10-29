"""
One cluster member: its editable fields, its hardware, and evacuate and restore.

Incus decides the database roles itself (database, database-leader, database-standby); a member
can only be given or relieved of the others. An evacuation that would move a stack's instance to
another member is refused: a stack lives on one member, with its volumes (ADR 0008).
"""

from domains.cluster import gpus
from domains.cluster.connection import incus_for, registered_cluster
from domains.cluster.models import MemberAction
from infrastructure.database import db
from infrastructure.incus import IncusError, IncusUnreachable, NotFound, Outcome
from shared.problem_details import ProblemDetailError

SETTABLE_ROLES = ("event-hub", "ovn-chassis")
SCHEDULER = ("all", "manual", "group")
EVACUATE_MODES = ("stop", "migrate", "live-migrate")
STACK_KEY = "user.corral.stack"
WAIT_SECONDS = 90
GiB = 2**30


def _read(incus, name: str):
    try:
        return incus.member(name)
    except NotFound:
        raise ProblemDetailError(404, "No such member",
                                 f"{name} is not a cluster member.") from None


def _record(principal: str, member: str, action: str, outcome: str, message: str = "",
            detail: str = "") -> None:
    db.session.add(MemberAction(principal=principal, member=member, action=action,
                                outcome=outcome, detail=detail[:500] or None,
                                message=message[:4000] or None))
    db.session.commit()


def _fields(data: dict) -> dict:
    config = data.get("config") or {}
    return {"name": data.get("server_name"), "description": data.get("description") or "",
            "roles": data.get("roles") or [], "failure_domain": data.get("failure_domain") or "",
            "groups": data.get("groups") or [], "status": data.get("status"),
            "message": data.get("message"), "architecture": data.get("architecture"),
            "url": data.get("url"),
            "scheduler": config.get("scheduler.instance") or "all"}


def describe(name: str) -> dict:
    with incus_for(registered_cluster()) as incus:
        member = _fields(_read(incus, name).data)
        try:
            groups = incus.cluster_groups()
        except (IncusError, IncusUnreachable):
            groups = None
    return {**member, "available_groups": groups, "settable_roles": list(SETTABLE_ROLES),
            "history": history(name)}


def update(name: str, changes: dict, principal: str) -> dict:
    """Changes any of description, failure_domain, groups, roles (the settable ones) and
    scheduler; leaves the database roles and every other config key as read."""
    problems = []
    roles = changes.get("roles")
    if roles is not None and (not isinstance(roles, list) or set(roles) - set(SETTABLE_ROLES)):
        problems.append(f"roles: only {', '.join(SETTABLE_ROLES)} can be set")
    groups = changes.get("groups")
    if groups is not None and (not isinstance(groups, list) or not groups
                               or not all(isinstance(g, str) and g for g in groups)):
        problems.append("groups: at least one group")
    if changes.get("scheduler") is not None and changes["scheduler"] not in SCHEDULER:
        problems.append(f"scheduler: one of {', '.join(SCHEDULER)}")
    for key in ("description", "failure_domain"):
        if changes.get(key) is not None and not isinstance(changes[key], str):
            problems.append(f"{key}: text")
    if problems:
        raise ProblemDetailError(422, "Invalid member change", "; ".join(problems))

    with incus_for(registered_cluster()) as incus:
        current = _read(incus, name)
        data = current.data
        held = [r for r in data.get("roles") or [] if r not in SETTABLE_ROLES]
        config = dict(data.get("config") or {})
        if changes.get("scheduler") is not None:
            if changes["scheduler"] == "all":
                config.pop("scheduler.instance", None)
            else:
                config["scheduler.instance"] = changes["scheduler"]
        after = {
            "description": changes.get("description", data.get("description") or ""),
            "roles": held + ([r for r in SETTABLE_ROLES if r in roles] if roles is not None
                             else [r for r in data.get("roles") or [] if r in SETTABLE_ROLES]),
            "failure_domain": changes.get("failure_domain",
                                          data.get("failure_domain") or "default"),
            "groups": groups if groups is not None else data.get("groups") or [],
            "config": config,
        }
        before = _fields(data)
        changed = [k for k in ("description", "failure_domain", "groups", "scheduler")
                   if k in changes and changes[k] is not None and changes[k] != before[k]]
        if roles is not None and sorted(after["roles"]) != sorted(before["roles"]):
            changed.append("roles")
        detail = ", ".join(changed) or "nothing"
        try:
            incus.update_member(name, etag=current.etag, **after)
        except (IncusError, IncusUnreachable) as error:
            _record(principal, name, "edit", "failed", str(error), detail)
            raise ProblemDetailError(409 if "412" in str(error) else 502,
                                     "The member was not changed", str(error)) from None
        _record(principal, name, "edit", "succeeded", f"edit {name}", detail)
        return _fields(incus.member(name).data)


def _stack_instances(incus, name: str) -> list[str]:
    return sorted(i["name"] for i in incus.list_instances(incus.all_projects(name))
                  if (i.get("config") or {}).get(STACK_KEY))


def change_state(name: str, action: str, principal: str, *, mode: str | None = None,
                 confirm: str | None = None) -> dict:
    if action not in ("evacuate", "restore"):
        raise ProblemDetailError(422, "Invalid action", "evacuate or restore")
    if action == "evacuate":
        mode = mode or "stop"
        if mode not in EVACUATE_MODES:
            raise ProblemDetailError(422, "Invalid mode", f"one of {', '.join(EVACUATE_MODES)}")
        if confirm != name:
            raise ProblemDetailError(422, "Confirmation required",
                                     f"Type the member's name ({name}) to evacuate it.")
    with incus_for(registered_cluster()) as incus:
        _read(incus, name)
        if action == "evacuate" and mode != "stop":
            stacked = _stack_instances(incus, name)
            if stacked:
                message = (f"{', '.join(stacked)} belong to stacks, which live on one member "
                           f"with their volumes (ADR 0008): evacuate with mode stop")
                _record(principal, name, action, "refused", message, mode)
                raise ProblemDetailError(409, "A stack would move", message)
        try:
            operation = incus.change_member_state(name, action, mode)
            result = incus.wait(operation, WAIT_SECONDS)
        except (IncusError, IncusUnreachable) as error:
            _record(principal, name, action, "failed", str(error), mode or "")
            raise ProblemDetailError(502, f"The member was not {action}d", str(error)) from None
    what = f"{action} {name}"
    if result.outcome is Outcome.SUCCESS:
        outcome, message = "succeeded", what
    elif result.outcome in (Outcome.FAILURE, Outcome.CANCELLED):
        outcome, message = "failed", f"{what}: {result.error or result.outcome.value}"
    elif result.outcome is Outcome.TIMED_OUT:
        outcome, message = "unknown", (f"{what}: still running after {WAIT_SECONDS} s; the "
                                       f"member's status says when it is done")
    else:
        outcome, message = "unknown", f"{what}: the Incus operation vanished; read the member"
    _record(principal, name, action, outcome, message, mode or "")
    return {"action": action, "outcome": outcome, "message": message}


def history(name: str, limit: int = 50) -> list[dict]:
    rows = db.session.execute(db.select(MemberAction).where(MemberAction.member == name)
                              .order_by(MemberAction.id.desc()).limit(limit)).scalars()
    return [{"principal": r.principal, "action": r.action, "detail": r.detail,
             "outcome": r.outcome, "message": r.message, "at": r.at.isoformat()} for r in rows]


# -- hardware ---------------------------------------------------------------------------------

def _disk_kind(disk: dict) -> str:
    if disk.get("type") == "nvme":
        return "nvme"
    if disk.get("removable"):
        return "removable"
    # Incus reports rpm 0 for a non-rotational disk and 1 for a rotational one of unknown speed.
    return "ssd" if disk.get("rpm") == 0 else "hdd"


def hardware_digest(resources: dict, pools: list[dict]) -> dict:
    """What the panel shows of /1.0/resources: no CPU flags, no per-thread list. `pools` are
    the member's pools with their `source`, so a disk says which pool it backs."""
    cpu = resources.get("cpu") or {}
    sockets = [{"name": s.get("name"), "vendor": s.get("vendor"),
                "cores": len(s.get("cores") or []),
                "threads": sum(len(c.get("threads") or []) for c in s.get("cores") or []),
                "frequency": s.get("frequency"), "frequency_turbo": s.get("frequency_turbo"),
                "cache": [{"level": c.get("level"), "type": c.get("type"), "size": c.get("size")}
                          for c in s.get("cache") or []]}
               for s in cpu.get("sockets") or []]
    memory = resources.get("memory") or {}

    def backs(ids: list[str]) -> list[str]:
        paths = {f"/dev/{i}" for i in ids}
        return sorted(p["name"] for p in pools if p.get("source") in paths)

    disks = []
    for disk in (resources.get("storage") or {}).get("disks") or []:
        partitions = [{"id": p.get("id"), "size": p.get("size"),
                       "pools": backs([p.get("id")])} for p in disk.get("partitions") or []]
        disks.append({"id": disk.get("id"), "model": disk.get("model"), "kind": _disk_kind(disk),
                      "size": disk.get("size"), "rpm": disk.get("rpm"),
                      "serial": disk.get("serial"), "firmware": disk.get("firmware_version"),
                      "read_only": bool(disk.get("read_only")),
                      "pools": backs([disk.get("id")]), "partitions": partitions})
    nics = []
    for card in (resources.get("network") or {}).get("cards") or []:
        for port in card.get("ports") or [{}]:
            nics.append({"id": port.get("id"), "product": card.get("product"),
                         "vendor": card.get("vendor"), "driver": card.get("driver"),
                         "address": port.get("address"), "link": port.get("link_detected"),
                         "speed": port.get("link_speed"), "duplex": port.get("link_duplex")})
    usb = [{"product": u.get("product"), "vendor": u.get("vendor")}
           for u in (resources.get("usb") or {}).get("devices") or []]
    system = resources.get("system") or {}
    load = resources.get("load") or {}
    return {
        "status": "ok",
        "cpu": {"architecture": cpu.get("architecture"), "threads": cpu.get("total"),
                "sockets": sockets},
        "memory": {"total": memory.get("total"), "used": memory.get("used"),
                   "hugepages_total": memory.get("hugepages_total")},
        "disks": disks, "network": nics, "gpus": gpus.cards(resources), "usb": usb,
        "pci_devices": (resources.get("pci") or {}).get("total"),
        "system": {"vendor": system.get("vendor"), "product": system.get("product"),
                   "type": system.get("type"),
                   "motherboard": (system.get("motherboard") or {}).get("product"),
                   "firmware": " ".join(filter(None, [(system.get("firmware") or {}).get(k)
                                                      for k in ("vendor", "version", "date")])),
                   "chassis": (system.get("chassis") or {}).get("type")},
        "load": {"1m": load.get("Average1Min"), "5m": load.get("Average5Min"),
                 # Incus names /proc/loadavg's third field (15 min) Average10Min.
                 "15m": load.get("Average10Min"),
                 "processes": load.get("Processes")},
    }


def hardware(name: str) -> dict:
    """Unknown, with the reason, when the member cannot be read (ADR 0005)."""
    with incus_for(registered_cluster()) as incus:
        try:
            scope = incus.member_scope(name)
            resources = incus.resources(scope)
        except (IncusError, IncusUnreachable) as error:
            return {"status": "unknown", "reason": str(error)}
        pools = []
        try:
            for pool in incus.pools():
                source = (incus.pool(scope, pool["name"]).config or {}).get("source")
                pools.append({"name": pool["name"], "source": source})
        except (IncusError, IncusUnreachable):
            pass     # which pool a disk backs is then not said; the disks still are
        try:
            held = gpus.holders(incus.list_instances(incus.all_projects()), name)
        except (IncusError, IncusUnreachable):
            held = None
    digest = hardware_digest(resources, pools)
    for card in digest["gpus"]:
        # None when the instances could not be read: unknown, not free (ADR 0018).
        card["holders"] = None if held is None else [
            {k: h[k] for k in ("instance", "kind", "type", "running")}
            for h in held if h["pci"] in (card["pci"], None)]
    return digest


def activity(limit: int = 100) -> list[dict]:
    rows = db.session.execute(db.select(MemberAction).order_by(MemberAction.id.desc())
                              .limit(limit)).scalars()
    return [{"principal": r.principal, "member": r.member, "action": r.action,
             "detail": r.detail, "outcome": r.outcome, "message": r.message,
             "at": r.at.isoformat()} for r in rows]
