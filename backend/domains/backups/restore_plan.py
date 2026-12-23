"""
The plan of a restore, and of deleting what a restore left (ADR 0020, "Restore"; ADR 0005). Like
a stack's plan (domains/stacks/planner.py) it reads Incus, writes nothing, and is refused when it
would be built on something that could not be read.

Applying it is two operations (domains/backups/restore.py): the actions of phase `import` run
while the stack runs, and those of phase `swap` with the services that mount the volumes stopped.

Incus writes an import's whole body to the target member's backups directory before it answers,
and keeps it until it has extracted it (lab/README.md, "Volume import for a restore"). That
directory is the member's own disk unless `storage.backups_volume` names a volume, and Incus
gives the free space of a volume only. So the plan books the largest archive there when it can
read the room, and otherwise goes on only when it was asked to.
"""

from dataclasses import dataclass, field

from domains.backups import swap
from domains.backups.restore_actions import ACTIONS, KEPT, LEFT
from domains.cluster.sizes import parse_size
from domains.stacks import names, planner
from domains.stacks.observe import describe, everything, snapshot
from infrastructure.incus import IncusError, IncusUnreachable, ScopeError
from infrastructure.incus.ownership import (
    BACKUP_KEY,
    REPLACED_KEY,
    RESTORE_KEY,
    ROLE_KEY,
    STACK_KEY,
)

SAME, DIFFERS, SET = "same", "differs", "set"
ONLY_IN_BACKUP, NOT_IN_BACKUP = "only-in-backup", "not-in-backup"
IMPORT, SWAP = "import", "swap"
_VOLUME_KEY = "user.corral.volume"
SPOOL_KEY = "storage.backups_volume"        # a member's own server key: "<pool>/<volume>"
_SPOOL_PROJECT = "default"                  # where Incus keeps a member's own volumes
ACCEPT_SPOOL = "accept_unknown_spool"       # the request's field that goes on without the room


class NothingLeft(Exception):
    """Incus holds no volume of that restore."""


class Refused(planner.PlanRefused):
    """A restore plan that was refused once everything was read. `spool` is the section the plan
    would have had: whoever asks reads there whether the room is the unknown, and may ask again
    with ACCEPT_SPOOL."""

    def __init__(self, problems: list[str], spool: dict):
        super().__init__(problems)
        self.spool = spool


@dataclass(frozen=True)
class Asked:
    """What a restore plan is asked for, once the request and the database have been read."""
    restore: str                        # R: names the volumes, and is the first plan's id
    continues: bool
    same_stack: bool
    backup: dict                        # the plan's `backup` section
    # One per backup volume, in the backup's order: from, to, backup_size, bytes, stored and
    # sha256. A plan that continues also says `mode`, `imported`, `placed` and, for an import
    # whose end nobody knows, the Incus operation it `waits` on.
    volumes: list[dict]
    secrets: list[dict]                 # the plan's `secrets` section (`secret_states`)
    notes: list[str] = field(default_factory=list)
    # Instances an earlier plan of this restore stopped: they are owed a start and a probe.
    resume: frozenset[str] = frozenset()
    # Go on when the room where Incus spools the archives cannot be read.
    accept_spool: bool = False


def secret_states(declared: list[str], current: dict, held: dict, same_stack: bool) -> list[dict]:
    """Each secret's name and what the restore does with it, never a value. Into the same stack
    the current values stay; into another, the ones it declares are set from the backup."""
    states = []
    for name in sorted(set(declared) | set(held)):
        if name not in declared:
            state = ONLY_IN_BACKUP
        elif name not in held:
            state = NOT_IN_BACKUP
        elif current.get(name) == held[name]:
            state = SAME
        else:
            state = DIFFERS if same_stack else SET
        states.append({"name": name, "state": state})
    return states


def _amount(size: int) -> str:
    for unit, scale in (("GiB", 2**30), ("MiB", 2**20), ("KiB", 2**10)):
        if size >= scale:
            return f"{size / scale:.1f} {unit}"
    return f"{size} B"


def _action(name: str, target: str, summary: str, params: dict, phase: str) -> dict:
    return {"action": name, "target": target, "summary": summary, "params": params,
            "timeout": ACTIONS[name].timeout, "phase": phase}


def _holder(volume: dict) -> str:
    stack = (volume.get("config") or {}).get(STACK_KEY)
    return f"stack {stack}" if stack else "nobody (unmanaged)"


def _where(volume: dict) -> tuple:
    return volume.get("project") or "default", volume.get("location") or None, volume.get("pool")


def _sorted(rows: list[list]) -> list[list]:
    return sorted(rows, key=lambda row: [value or "" for value in row])


def _disks(instance: dict):
    for name, device in (instance.get("devices") or {}).items():
        if device.get("type") == "disk":
            yield name, device


class Seen:
    """What Incus holds, as far as work on this stack's volumes cares."""

    def __init__(self, stack_id: str, instances: list[dict], volumes: list[dict],
                 importing: frozenset[str] = frozenset()):
        self.stack = stack_id
        self.volumes = volumes
        self.instances = instances
        self.importing = importing      # the stack's volumes that Incus is importing now
        # A backup's copies come and go while the stack runs, and are no plan's business.
        self.mine = [v for v in volumes if (v.get("config") or {}).get(STACK_KEY) == stack_id
                     and not (v.get("config") or {}).get(BACKUP_KEY)]
        self.own = [i for i in instances if (i.get("config") or {}).get(STACK_KEY) == stack_id]

    def owned(self) -> list[dict]:
        found = [describe(names.INSTANCE, i) for i in self.own]
        found += [describe(names.VOLUME, v) for v in self.mine]
        return sorted(found, key=lambda o: (o["kind"], o["project"], o["name"]))

    def observed(self) -> list:
        """What a plan here depends on, for its hash: the stack's objects as every plan sees
        them, then each volume's part in a restore, then where each disk device points."""
        keys = [[v["name"], *((v.get("config") or {}).get(key)
                              for key in (RESTORE_KEY, REPLACED_KEY, ROLE_KEY))]
                for v in self.mine]
        disks = [[i["name"], name, device.get("pool"), device.get("source")]
                 for i in self.own for name, device in _disks(i)]
        return [snapshot(self.owned()), _sorted(keys), _sorted(disks)]

    def of_restores(self) -> dict[str, list[tuple[dict, str]]]:
        """restore id -> each volume it kept (KEPT) or imported and left (LEFT), by name."""
        found: dict[str, list] = {}
        for volume in sorted(self.mine, key=lambda v: v["name"]):
            config = volume.get("config") or {}
            for key, kind in ((REPLACED_KEY, KEPT), (RESTORE_KEY, LEFT)):
                if config.get(key):
                    found.setdefault(config[key], []).append((volume, kind))
        return found

    def swapping(self, stack_name: str, restore: str) -> list[str]:
        """The derived names whose swap by `restore` began and did not finish: the stack's
        volume is under another name, or the restored one has its name and is not yet marked
        as the stack's. A volume that was imported and never renamed is neither."""
        current = {(v.get("config") or {}).get(_VOLUME_KEY): v["name"] for v in self.mine}
        found = self.of_restores().get(restore, [])
        cut = []
        for role in sorted({(v.get("config") or {}).get(ROLE_KEY) or "" for v, _ in found}):
            name = names.volume_name(stack_name, role)
            moved_aside = role in current and current[role] != name
            in_place_unmarked = any(
                kind == LEFT and v["name"] == name
                and ((v.get("config") or {}).get(ROLE_KEY) or "") == role for v, kind in found)
            if moved_aside or in_place_unmarked:
                cut.append(name)
        return cut

    def mounting(self, project: str, pool: str, sources: set[str]):
        """(instance, device name) for every disk device on one of these volumes."""
        for instance in self.instances:
            if (instance.get("project") or "default") != project:
                continue
            for name, device in _disks(instance):
                if device.get("pool") == pool and device.get("source") in sources:
                    yield instance, name


def _importing(incus, volume: dict) -> bool:
    project, member, pool = _where(volume)
    # An import names its member, so a volume without one is not corral's import.
    return bool(member) and incus.find_volume_import(
        incus.scope(project, target=member), pool, volume["name"]) is not None


def look(incus, stack_id: str) -> Seen:
    """Only a volume that still carries a restore's key can be under an import, so Incus is
    asked about those alone."""
    seen = Seen(stack_id, *everything(incus))
    seen.importing = frozenset(
        volume["name"] for volume in seen.mine
        if (volume.get("config") or {}).get(RESTORE_KEY) and _importing(incus, volume))
    return seen


# -- where Incus spools an import -----------------------------------------------------------------

def _spool_free(incus, member: str, volume: str) -> int | None:
    """What is left of the quota of the member's backups volume, or None when Incus does not
    say: no quota, a driver that does not measure use, or a volume it does not find."""
    pool, _, name = volume.partition("/")
    try:
        usage = incus.volume_state(incus.scope(_SPOOL_PROJECT, target=member), pool, "custom",
                                   name).get("usage") or {}
    except (IncusError, ScopeError):
        return None
    total, used = usage.get("total"), usage.get("used")
    return total - used if total and used is not None else None


def spool(incus, member: str, needed: int, accept: bool) -> tuple[dict, list[str], list[str]]:
    """(the plan's `spool` section, problems, notes) for an import whose largest archive is
    `needed` bytes. Room that is known and too small refuses the plan whatever was asked; room
    that is unknown refuses it unless the request accepted that."""
    volume = incus.server_config(incus.member_scope(member)).get(SPOOL_KEY) or None
    free = _spool_free(incus, member, volume) if volume and needed else None
    section = {"member": member, "volume": volume, "needed": needed, "free": free,
               "accepted": False}
    if not needed:
        return section, [], []
    written = (f"Incus on {member} writes each archive whole to its backups directory before "
               f"it extracts it (up to {_amount(needed)} here)")
    if free is not None:
        if needed <= free:
            return section, [], []
        return section, [f"{written}, and the volume it keeps them on, {volume}, has "
                         f"{_amount(free)} free"], []
    unknown = (f"the room left on its volume {volume} could not be read" if volume else
               f"that is the member's own disk, whose free space Incus does not give "
               f"(no {SPOOL_KEY} is set)")
    if not accept:
        return section, [f"{written}, and {unknown}. A plan is never built on an unknown: ask "
                         f"again with {ACCEPT_SPOOL} to go on without it"], []
    section["accepted"] = True
    return section, [], [f"{written}, and {unknown}. This plan goes on without knowing it: an "
                         f"import that finds no room fails before any service is stopped, and "
                         f"a full disk may trouble the member itself."]


# -- a restore ------------------------------------------------------------------------------------

def plan_restore(incus, cluster, stack, revision, asked: Asked,
                 secrets_set: set[str]) -> planner.PlanResult:
    manifest = revision.normalized
    project = manifest["metadata"]["project"]
    declared = manifest["spec"].get("volumes") or {}
    try:
        site = planner.facts(incus, cluster, stack, manifest)
        seen = look(incus, stack.id)
        free = planner.free_space(incus, site.member)
    except (IncusError, IncusUnreachable) as error:
        raise planner.PlanRefused([f"Incus could not be read: {error}"]) from None

    problems, volumes, bookings = [], [], {}
    devices: dict[str, dict] = {}       # instance -> device -> the name it has to carry
    work = False                        # whether anything is left to do with the services down
    roles: dict[str, list] = {}
    for volume in seen.mine:
        config = volume.get("config") or {}
        if config.get(_VOLUME_KEY):
            roles.setdefault(config[_VOLUME_KEY], []).append(volume["name"])
    for role, holders in sorted(roles.items()):
        if len(holders) > 1:
            problems.append(f"two volumes carry user.corral.volume={role}: "
                            f"{', '.join(sorted(holders))}")
    for other in sorted({(v.get("config") or {}).get(RESTORE_KEY) for v in seen.mine}
                        - {None, asked.restore}):
        problems.append(f"restore {other} did not finish: continue it or delete what it left "
                        f"(the stack's page) before another restore")

    for index, entry in enumerate(asked.volumes):
        role = entry["to"]
        pool, size = declared[role].get("pool") or site.pool, declared[role]["size"]
        name = names.volume_name(stack.name, role)
        arriving = swap.incoming_name(asked.restore, index)
        aside = swap.kept_name(asked.restore, index)
        place = (project, site.member, pool)
        parts = {}
        for wanted in (name, arriving, aside):
            parts[wanted] = None
            for found in (v for v in seen.volumes if v["name"] == wanted):
                if found not in seen.mine:
                    problems.append(f"volume {_where(found)[0]}/{wanted} already exists and "
                                    f"belongs to {_holder(found)}")
                elif _where(found) != place:
                    problems.append(f"volume {wanted} is in project {_where(found)[0]} on "
                                    f"{_where(found)[1]} in pool {_where(found)[2]}, not in "
                                    f"{project} on {site.member} in {pool}")
                else:
                    parts[wanted] = swap.part(found.get("config"), stack.id, asked.restore, role)
        n, i, k = parts[name], parts[arriving], parts[aside]
        imported = bool(entry.get("imported"))
        mode = entry.get("mode") or (swap.REPLACE if n == swap.CURRENT else swap.CREATE)
        moves = []
        if entry.get("placed"):
            pass                        # its swap is over; what it kept may be gone since
        elif imported:
            try:
                moves = swap.left(mode, n, i, k)
            except swap.Incoherent as error:
                problems.append(f"volume {role}: {error}")
        elif (n, k) != (swap.CURRENT if mode == swap.REPLACE else None, None) \
                or i not in (None, swap.INCOMING):
            # Not imported yet, so nothing of the swap can have begun.
            problems.append(
                f"volume {role}: {name} "
                + (f"is {n}" if n else "is not there") + (f", {arriving} is {i}" if i else "")
                + (f", {aside} is {k}" if k else "") + "; a restore starts from the stack's own "
                "volume, or from none")
        if not imported:
            bookings[pool] = bookings.get(pool, 0) + parse_size(size)
        replaces = mode == swap.REPLACE
        if replaces:
            for instance, device in seen.mounting(project, pool, {name, aside}):
                if instance in seen.own:
                    devices.setdefault(instance["name"], {})[device] = name
                    work = work or instance["devices"][device].get("source") != name
                else:
                    problems.append(f"instance {instance.get('project') or 'default'}/"
                                    f"{instance['name']}, which is not this stack's, mounts "
                                    f"{instance['devices'][device].get('source')}")
            for instance in seen.own:
                declared_device = names.VOLUME_DEVICE_PREFIX + role
                if dict(_disks(instance)).get(declared_device) is not None:
                    devices.setdefault(instance["name"], {})[declared_device] = name
                    work = work or instance["devices"][declared_device].get("source") != name
        work = work or not imported or bool(moves)
        volumes.append({
            "from": entry["from"], "to": role, "mode": mode, "name": name, "pool": pool,
            "size": size, "backup_size": entry["backup_size"], "bytes": entry["bytes"],
            "stored": entry["stored"], "sha256": entry["sha256"], "incoming": arriving,
            "kept": aside if replaces else None, "imported": imported,
        })

    for instance in seen.own:
        if instance["name"] in devices and instance.get("status") not in ("Running", "Stopped"):
            problems.append(f"instance {instance['name']} mounts a volume to replace and is "
                            f"{instance.get('status')}; it has to be running or stopped")
    try:
        cycle = planner.service_cycle(incus, cluster, site, manifest, seen.owned(),
                                      set(devices) if work else set(), asked.resume)
    except (IncusError, IncusUnreachable) as error:
        raise planner.PlanRefused([f"Incus could not be read: {error}"]) from None
    problems += cycle.problems

    to_set = [s["name"] for s in asked.secrets if s["state"] == SET]
    if to_set and seen.own:
        problems.append(
            f"the backup would set secret(s) {', '.join(to_set)}, and this stack has instances "
            f"made with the current values; changing a secret under running services comes "
            f"with PLAN phase 3")
    problems += planner.capacity(incus, site, bookings, free)
    largest = max((v["bytes"] for v in volumes if not v["imported"]), default=0)
    try:
        spooled, refused, spool_notes = spool(incus, site.member, largest, asked.accept_spool)
    except (IncusError, IncusUnreachable) as error:
        raise planner.PlanRefused([f"Incus could not be read: {error}"]) from None
    problems += refused
    if problems:
        raise Refused(problems, spooled)

    actions = []
    for index, volume in enumerate(volumes):
        if volume["imported"]:
            continue
        waits = asked.volumes[index].get("waits")
        actions.append(_action(
            "import-volume", volume["incoming"],
            f"+ volume {volume['to']}: import {volume['from']} from the backup "
            f"({_amount(volume['bytes'])})",
            {"index": index, **({"waits": waits} if waits else {})}, IMPORT))
    actions += [{**action, "phase": SWAP} for action in cycle.stops]
    for index, volume in enumerate(volumes):
        if volume["kept"]:
            actions.append(_action(
                "keep-volume", volume["name"],
                f"~ volume {volume['to']}: keep the current one as {volume['kept']}",
                {"index": index}, SWAP))
    for index, volume in enumerate(volumes):
        actions.append(_action("place-volume", volume["name"],
                               f"~ volume {volume['to']}: put the restored one in place",
                               {"index": index}, SWAP))
    pointing = [_action(
        "point-devices", obj["name"],
        f"  {obj['service'] or obj['name']}: mount "
        f"{', '.join(sorted(set(devices[obj['name']].values())))}",
        {"project": obj["project"], "member": obj["member"], "name": obj["name"],
         "service": obj["service"], "slot": obj["slot"], "devices": devices[obj["name"]]}, SWAP)
        for obj in seen.owned() if obj["kind"] == names.INSTANCE and obj["name"] in devices]
    setting = [_action("set-secrets", stack.name,
                       f"  secrets: set {', '.join(to_set)} from the backup",
                       {"names": to_set}, SWAP)] if to_set else []
    marking = [_action("mark-placed", volume["name"],
                       f"~ volume {volume['to']}: make the restored one the stack's volume",
                       {"index": index}, SWAP) for index, volume in enumerate(volumes)]
    # Marking is the swap's last write: an apply plan refuses the stack until the devices name
    # the restored volumes and the secrets are the backup's.
    actions += [*pointing, *setting, *marking]
    actions += [{**action, "phase": SWAP} for action in cycle.starts]

    notes = list(asked.notes)
    notes += [f"secret {s['name']} differs from the backup's; the current value stays"
              for s in asked.secrets if s["state"] == DIFFERS]
    # An archive's size bounds its files from above, so this says only that they may not fit.
    notes += [f"the archive of {v['from']} is {_amount(v['bytes'])}, more than the {v['size']} "
              f"of volume {v['to']}: if its files do not fit, a pool that enforces the size "
              f"fails the import once Incus has all of it"
              for v in volumes if not v["imported"] and v["bytes"] > parse_size(v["size"])]
    notes += spool_notes
    document = {
        "kind": "restore", "stack": stack.name, "project": project, "member": site.member,
        "revision": revision.number, "from_revision": stack.applied_revision,
        "restore": asked.restore, "continues": asked.restore if asked.continues else None,
        "backup": asked.backup, "volumes": volumes, "secrets": asked.secrets,
        "services": cycle.services,
        "space": [{"pool": pool, "member": site.member, "needed": amount, "free": free[pool]}
                  for pool, amount in sorted(bookings.items())],
        "spool": spooled,
        "books": dict(sorted(bookings.items())), "actions": actions, "notes": notes,
    }
    # What is free is left out of the hash: it changes while the plan is read.
    hashed = {key: value for key, value in document.items() if key != "space"}
    hashed["spool"] = {key: value for key, value in spooled.items() if key != "free"}
    return planner.PlanResult(
        document, planner.plan_hash(hashed, seen.observed(), revision.digest,
                                    sorted(secrets_set)), site.member)


# -- deleting what a restore kept, or left --------------------------------------------------------

def clear_problems(seen: Seen, stack_name: str, restore: str,
                   unplaced: list[str] | tuple = ()) -> list[str]:
    """Why the volumes `restore` kept or left cannot be deleted now. `unplaced` names the
    stack's volumes that the restore, unfinished and the stack's latest, has not recorded as in
    place (domains/backups/restore.py)."""
    # One of these volumes may hold the stack's data under another name.
    problems = [f"volume {name} is not in place: restore {restore} began to swap it and did not "
                f"finish. Continue the restore first."
                for name in seen.swapping(stack_name, restore)]
    found = seen.of_restores().get(restore, [])
    if any(kind == KEPT for _, kind in found):
        # Incus may show the swap as done while its last answer was lost. Without what it kept,
        # the steps that would confirm it find a state no restore leaves.
        problems += [f"restore {restore} has not recorded volume {role} as in place: continue "
                     f"it first" for role in unplaced]
    for volume, _ in found:
        project, _, pool = _where(volume)
        if volume["name"] in seen.importing:
            # Incus would hold the delete until the import ended, well, and then make it (lab).
            problems.append(f"Incus is still importing volume {volume['name']}: nothing is "
                            f"deleted under a running import. Wait for it to end.")
        problems += [f"instance {instance['name']} still mounts {volume['name']} "
                     f"(device {device})"
                     for instance, device in seen.mounting(project, pool, {volume["name"]})]
    return problems


def plan_clear(incus, stack, restore: str,
               unplaced: list[str] | tuple = ()) -> planner.PlanResult:
    """Delete every volume of the stack that restore `restore` kept or imported. It is read from
    the volumes' keys alone, so it also serves a restore that corral has no record of."""
    try:
        seen = look(incus, stack.id)
    except (IncusError, IncusUnreachable) as error:
        raise planner.PlanRefused([f"Incus could not be read: {error}"]) from None
    found = seen.of_restores().get(restore)
    if not found:
        raise NothingLeft(restore)
    problems = clear_problems(seen, stack.name, restore, unplaced)
    if problems:
        raise planner.PlanRefused(problems)
    actions, volumes = [], []
    for volume, kind in found:
        config, (project, member, pool) = volume.get("config") or {}, _where(volume)
        role = config.get(ROLE_KEY) or ""
        what = (f"what the restore replaced of {role}" if kind == KEPT
                else f"what the restore imported for {role} and never put in place")
        actions.append({
            "action": "delete-restore-volume", "target": volume["name"],
            "summary": f"- volume {volume['name']}: delete {what} "
                       f"({config.get('size') or 'no size'}, its data is lost)",
            "params": {"project": project, "member": member, "pool": pool,
                       "name": volume["name"], "kind": kind, "role": role},
            "timeout": ACTIONS["delete-restore-volume"].timeout})
        volumes.append({"name": volume["name"], "role": role, "pool": pool,
                        "size": config.get("size") or "", "kind": kind})
    document = {"kind": "restore-clear", "stack": stack.name, "project": stack.project,
                "member": stack.member or "", "revision": None,
                "from_revision": stack.applied_revision, "restore": restore,
                "volumes": volumes, "actions": actions, "notes": [], "books": {}}
    return planner.PlanResult(document, planner.plan_hash(document, seen.observed(), None, []),
                              stack.member or "")
