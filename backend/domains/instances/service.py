"""
Direct actions on any instance (ADR 0015): state, console, logs, metrics, config, snapshots
and delete, each one checked against what the instance is (a stack's, or unmanaged), its role, and
recorded.

The target the Incus client gets is read from the instance itself: `UNMANAGED` when it has no
`user.corral.stack`, otherwise its stack as an `Owner`. The client re-reads the instance before
every write, so an instance that changed hands in between is refused there.
"""

import re
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from jsonschema import Draft202012Validator

from domains.cluster import warnings
from domains.cluster.connection import incus_for, registered_cluster
from domains.instances.models import InstanceAction
from domains.stacks import manifest
from domains.stacks.models import Stack
from domains.stacks.planner import image_source
from infrastructure.database import db
from infrastructure.incus import (
    UNMANAGED,
    IncusError,
    IncusUnreachable,
    NotFound,
    Outcome,
    Owner,
    OwnershipError,
    ScopeError,
    disk_usage,
)
from infrastructure.incus.ownership import COPY_KEY, STACK_KEY
from shared.problem_details import ProblemDetailError

STATE_ACTIONS = ("start", "stop", "restart", "freeze", "unfreeze")
# What a VM's serial console carries besides text: CSI (colours, cursor moves), OSC (titles,
# systemd's boot markers), DCS and the stray two-byte escapes. Seen in a real console log.
ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|"
                  r"P[^\x1b]*\x1b\\|[@-Z\\-_])|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
WAIT_SECONDS = 120
BACKUP_HOURS = 24 * 30
# Incus's instance name rule: a host name label, which must not start with a digit or a hyphen.
NAME = re.compile(r"^[a-z]([a-z0-9-]{0,61}[a-z0-9])?$")
SNAPSHOT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
# Keys a direct config change may not touch: corral's own, Incus's volatile ones, and the image's
# description of itself.
FORBIDDEN = re.compile(r"^(user\.corral\.|volatile\.|image\.)")
# Incus's device name rule, roughly; Incus has the last word.
DEVICE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
# The root disk and the NIC are the cluster's stack pool and network (ADR 0014, ADR 0017).
FIXED_DEVICES = ("root", "eth0")


@dataclass
class Target:
    scope: object
    data: dict
    owner: object            # Owner or UNMANAGED
    stack: Stack | None
    copy_of: Stack | None = None

    @property
    def managed(self) -> bool:
        return self.owner is not UNMANAGED

    @property
    def copy_refusal(self) -> str | None:
        """Why nobody acts on it directly: what it says of the backup it is made from would not
        hold any more, and corral removes it."""
        original = (self.data.get("config") or {}).get(COPY_KEY)
        return original and (
            f"It is part of a temporary copy of stack "
            f"{self.copy_of.name if self.copy_of else original}, made to verify a backup (ADR "
            f"0020). corral starts and removes it by itself.")


def _record(principal: str, project: str, name: str, target: Target | None, action: str,
            outcome: str, message: str = "", detail: str = "") -> None:
    db.session.add(InstanceAction(
        principal=principal, project=project, instance=name, action=action, outcome=outcome,
        stack_id=target.stack.id if target and target.stack else None,
        detail=detail[:500] or None, message=message[:4000] or None))
    db.session.commit()


@contextmanager
def _incus():
    try:
        with incus_for(registered_cluster()) as incus:
            yield incus
    except IncusUnreachable as error:
        raise ProblemDetailError(502, "Incus could not be reached", str(error)) from None


def _target(incus, project: str, name: str) -> Target:
    try:
        scope = incus.scope(project)
        resource = incus.get_instance(scope, name)
    except ScopeError as error:
        raise ProblemDetailError(404, "No such project", str(error)) from None
    except NotFound:
        raise ProblemDetailError(404, "No such instance",
                                 f"{project}/{name} does not exist.") from None
    holder = (resource.data.get("config") or {}).get(STACK_KEY)
    if holder is None:
        return Target(scope, resource.data, UNMANAGED, None)
    original = resource.config.get(COPY_KEY)
    return Target(scope, resource.data, Owner(stack=holder, revision=0),
                  db.session.get(Stack, holder),
                  db.session.get(Stack, original) if original else None)


def refuse_copy(target: Target) -> None:
    if target.copy_refusal:
        raise ProblemDetailError(409, "Temporary copy", target.copy_refusal)


def _wait(incus, operation, what: str) -> tuple[str, str]:
    """A move or a copy can outlast the wait: it is then `unknown`, still running in Incus, and
    the instance's next read (or its events) says how it ended."""
    result = incus.wait(operation, WAIT_SECONDS)
    if result.outcome is Outcome.SUCCESS:
        return "succeeded", what
    if result.outcome in (Outcome.FAILURE, Outcome.CANCELLED):
        return "failed", f"{what}: {result.error or result.outcome.value}"
    if result.outcome is Outcome.TIMED_OUT:
        return "unknown", f"{what}: still running after {WAIT_SECONDS} s"
    return "unknown", f"{what}: the Incus operation vanished; read the instance again"


def _act(principal, project, name, action, run, *, detail="", only_unmanaged=False):
    """Resolve the target, refuse what the ADR does not allow, run, record, answer."""
    with _incus() as incus:
        target = _target(incus, project, name)
        if target.copy_refusal:
            _record(principal, project, name, target, action, "refused", target.copy_refusal,
                    detail)
            refuse_copy(target)
        if only_unmanaged and target.managed:
            stack = target.stack.name if target.stack else target.owner.stack
            _record(principal, project, name, target, action, "refused",
                    f"belongs to stack {stack}", detail)
            raise ProblemDetailError(409, "A stack's instance",
                                     f"{name} belongs to stack {stack}: change its manifest, or "
                                     f"plan its deletion (ADR 0015).")
        try:
            outcome, message = run(incus, target)
        except OwnershipError as error:
            _record(principal, project, name, target, action, "refused", str(error), detail)
            raise ProblemDetailError(409, "Refused by the ownership guard", str(error)) from None
        except IncusUnreachable as error:
            _record(principal, project, name, target, action, "unknown", str(error), detail)
            raise ProblemDetailError(502, "Incus could not be reached", str(error)) from None
        except IncusError as error:
            _record(principal, project, name, target, action, "failed", error.message, detail)
            raise ProblemDetailError(422, "Incus refused", error.message) from None
    _record(principal, project, name, target, action, outcome, message, detail)
    return {"action": action, "outcome": outcome, "message": message}


def _confirm(name: str, confirm: str | None) -> None:
    if confirm != name:
        raise ProblemDetailError(422, "Confirmation needed",
                                 f"Type the instance's name ({name}) to confirm.")


# -- reads ------------------------------------------------------------------------------------

def describe(project: str, name: str) -> dict:
    with _incus() as incus:
        target = _target(incus, project, name)
        try:
            state = incus.instance_state(target.scope, name)
            snapshots = incus.snapshots(target.scope, name)
            backups = incus.backups(target.scope, name)
        except IncusError as error:
            raise ProblemDetailError(502, "Incus could not be read", error.message) from None
        try:
            about = [w for w in warnings.unresolved(incus.warnings())
                     if w["entity"] == {"kind": "instance", "name": name, "project": project}]
        except (IncusError, IncusUnreachable):
            about = None         # unknown, not none
    data = target.data
    config = data.get("config") or {}
    return {
        "project": project, "name": name, "type": data.get("type"),
        "status": data.get("status"), "member": data.get("location"),
        "description": data.get("description"), "created_at": data.get("created_at"),
        "managed": target.managed,
        "stack": {"id": target.stack.id, "name": target.stack.name} if target.stack else
        ({"id": config.get(STACK_KEY), "name": None} if target.managed else None),
        "copy_of": config.get(COPY_KEY) and {
            "id": config[COPY_KEY], "name": target.copy_of.name if target.copy_of else None},
        "image": config.get("image.description"),
        "config": {k: v for k, v in sorted(config.items())
                   if not k.startswith("volatile.") and not k.startswith("environment.")},
        "environment_keys": sorted(k[len("environment."):] for k in config
                                   if k.startswith("environment.")),
        "devices": data.get("expanded_devices") or data.get("devices") or {},
        "own_devices": sorted(data.get("devices") or {}),
        "profiles": data.get("profiles") or [],
        "state": _state(state),
        "snapshots": [{"name": s.get("name"), "created_at": s.get("created_at"),
                       "expires_at": _expiry(s.get("expires_at")),
                       "stateful": s.get("stateful", False)} for s in snapshots],
        "backups": [{"name": b.get("name"), "created_at": b.get("created_at"),
                     "expires_at": _expiry(b.get("expires_at"))} for b in backups],
        "warnings": about,
        "displays": displays(target.stack, name),
    }


def displays(stack: Stack | None, name: str) -> list[dict]:
    """The routes with a display protocol of the service this instance is, in the stack's
    applied revision (ADR 0018). An unmanaged instance has none: a route belongs to a stack."""
    if stack is None:
        return []
    from domains.stacks.service import applied_services
    return [{"protocol": r["display"], "url": r["url"], "host": r["host"]}
            for service in applied_services(stack) if name in service["instances"]
            for r in service["routes"] if r.get("display")]


def _expiry(at: str | None) -> str | None:
    """Incus writes "never" as the zero time."""
    return None if not at or at.startswith("0001-") else at


NIC_COUNTERS = ("bytes_received", "bytes_sent", "packets_received", "packets_sent",
                "errors_received", "errors_sent", "packets_dropped_inbound",
                "packets_dropped_outbound")


def _state(state: dict) -> dict:
    """Counters for the panel's metrics: the panel computes rates from two readings."""
    network = {}
    for nic, values in (state.get("network") or {}).items():
        if nic == "lo":
            continue
        counters = values.get("counters") or {}
        network[nic] = {
            "addresses": [a.get("address") for a in values.get("addresses") or []
                          if a.get("scope") == "global"],
            "host_name": values.get("host_name") or None,
            "state": values.get("state"), "mtu": values.get("mtu"),
            **{key: counters.get(key) for key in NIC_COUNTERS},
        }
    memory = state.get("memory") or {}
    return {
        "status": state.get("status"), "pid": state.get("pid"),
        "processes": state.get("processes"),
        "cpu_usage_ns": (state.get("cpu") or {}).get("usage"),
        "memory_usage": memory.get("usage"), "memory_peak": memory.get("usage_peak"),
        "memory_total": memory.get("total"),
        "disk": {name: disk_usage(values) for name, values in
                 (state.get("disk") or {}).items()},
        "network": network,
    }


def console_log(project: str, name: str) -> str:
    with _incus() as incus:
        target = _target(incus, project, name)
        try:
            return clean_console(incus.console_log(target.scope, name))
        except IncusError as error:
            raise ProblemDetailError(422, "No console log", error.message) from None


def config_keys() -> list[dict]:
    """The instance keys the running Incus documents, for the config editor: everything but the
    keys corral does not change by hand. `<name>` in a key is a placeholder."""
    with _incus() as incus:
        try:
            sections = incus.config_metadata().get("instance") or {}
        except IncusError as error:
            raise ProblemDetailError(502, "Incus could not be read", error.message) from None
    keys = []
    for section, body in sections.items():
        for entry in body.get("keys") or []:
            for key, about in entry.items():
                if FORBIDDEN.match(key):
                    continue
                keys.append({"key": key, "section": section, "type": about.get("type"),
                             "description": about.get("shortdesc", ""),
                             "default": about.get("defaultdesc"),
                             "condition": about.get("condition"),
                             "live": about.get("liveupdate") == "yes"})
    return sorted(keys, key=lambda k: k["key"])


def logs(project: str, name: str) -> list[str]:
    with _incus() as incus:
        target = _target(incus, project, name)
        try:
            return incus.instance_logs(target.scope, name)
        except IncusError as error:
            raise ProblemDetailError(502, "Incus could not be read", error.message) from None


def log(project: str, name: str, log_name: str) -> str:
    with _incus() as incus:
        target = _target(incus, project, name)
        try:
            return clean_console(incus.instance_log(target.scope, name, log_name))
        except ScopeError:
            raise ProblemDetailError(404, "No such log", log_name) from None
        except NotFound:
            raise ProblemDetailError(404, "No such log",
                                     f"{name} has no {log_name} (yet, or any more).") from None
        except IncusError as error:
            raise ProblemDetailError(502, "Incus could not be read", error.message) from None


def clean_console(text: str) -> str:
    """A console log as text: escape sequences and control characters out, line ends kept."""
    return ANSI.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


def activity(limit: int = 100) -> list[dict]:
    """Every direct action on any instance, newest first (ADR 0015)."""
    rows = db.session.execute(db.select(InstanceAction).order_by(InstanceAction.id.desc())
                              .limit(limit)).scalars()
    return [{"principal": r.principal, "project": r.project, "instance": r.instance,
             "action": r.action, "detail": r.detail, "outcome": r.outcome,
             "message": r.message, "at": r.at.isoformat()} for r in rows]


def history(project: str, name: str, limit: int = 50) -> list[dict]:
    rows = db.session.execute(db.select(InstanceAction).filter_by(
        project=project, instance=name).order_by(InstanceAction.id.desc()).limit(limit)).scalars()
    return [{"principal": r.principal, "action": r.action, "detail": r.detail,
             "outcome": r.outcome, "message": r.message, "at": r.at.isoformat()} for r in rows]


# -- writes -----------------------------------------------------------------------------------

def change_state(project: str, name: str, action: str, principal: str,
                 force: bool = False) -> dict:
    if action not in STATE_ACTIONS:
        raise ProblemDetailError(422, "Unknown action", f"One of {', '.join(STATE_ACTIONS)}.")

    def run(incus, target):
        operation = incus.change_instance_state(
            target.scope, target.owner, name, action,
            timeout=30 if action in ("stop", "restart") else None, force=force)
        return _wait(incus, operation, f"{action} {name}")
    return _act(principal, project, name, action, run, detail="force" if force else "")


def update_config(project: str, name: str, changes: dict, principal: str) -> dict:
    """`{"set": {key: value}, "unset": [key]}`, for an unmanaged instance only."""
    to_set = changes.get("set") or {}
    to_unset = changes.get("unset") or []
    if not isinstance(to_set, dict) or not isinstance(to_unset, list) or \
            not (to_set or to_unset):
        raise ProblemDetailError(422, "Nothing to change", "Give `set` and/or `unset`.")
    bad = sorted(k for k in [*to_set, *to_unset] if not isinstance(k, str) or FORBIDDEN.match(k))
    if bad:
        raise ProblemDetailError(422, "Keys corral does not change",
                                 f"{', '.join(map(str, bad))}: corral's own keys, volatile keys "
                                 f"and the image's are not changed by hand.")
    if any(not isinstance(v, str) for v in to_set.values()):
        raise ProblemDetailError(422, "Values are text", "Every config value is a string.")
    detail = ", ".join([f"{k}={v}" if not k.startswith("environment.") else f"{k}=***"
                        for k, v in to_set.items()] + [f"-{k}" for k in to_unset])

    def run(incus, target):
        answer = incus.replace_instance_config(target.scope, target.owner, name, to_set,
                                               to_unset)
        if hasattr(answer, "path"):          # an async answer
            return _wait(incus, answer, f"config of {name}")
        return "succeeded", f"config of {name} changed"
    return _act(principal, project, name, "config", run, detail=detail, only_unmanaged=True)


def update_devices(project: str, name: str, changes: dict, principal: str) -> dict:
    """`{"set": {device: {"type": ..., key: value}}, "unset": [device]}`, for an unmanaged
    instance only. A device that is set replaces the one of that name whole."""
    to_set = changes.get("set") or {}
    to_unset = changes.get("unset") or []
    if not isinstance(to_set, dict) or not isinstance(to_unset, list) or \
            not (to_set or to_unset):
        raise ProblemDetailError(422, "Nothing to change", "Give `set` and/or `unset`.")
    names = [*to_set, *to_unset]
    bad = sorted(str(d) for d in names if not isinstance(d, str) or not DEVICE_NAME.match(d))
    if bad:
        raise ProblemDetailError(422, "Invalid device names", ", ".join(bad))
    fixed = sorted(d for d in names if d in FIXED_DEVICES)
    if fixed:
        raise ProblemDetailError(422, "Devices corral does not change",
                                 f"{', '.join(fixed)}: the root disk and the NIC come from the "
                                 f"cluster's stack pool and network.")
    for device, options in to_set.items():
        if not isinstance(options, dict) or not options.get("type") or \
                any(not isinstance(k, str) or not isinstance(v, str) for k, v in options.items()):
            raise ProblemDetailError(422, "Invalid device",
                                     f"{device}: text options, with a `type`.")
    detail = "; ".join([f"{d} " + " ".join(f"{k}={v}" for k, v in options.items())
                        for d, options in to_set.items()] + [f"-{d}" for d in to_unset])

    def run(incus, target):
        answer = incus.replace_instance_devices(target.scope, target.owner, name, to_set,
                                                to_unset)
        if hasattr(answer, "path"):          # an async answer
            return _wait(incus, answer, f"devices of {name}")
        return "succeeded", f"devices of {name} changed"
    return _act(principal, project, name, "devices", run, detail=detail, only_unmanaged=True)


def delete(project: str, name: str, confirm: str | None, principal: str) -> dict:
    _confirm(name, confirm)

    def run(incus, target):
        if target.data.get("status") == "Running":
            outcome, message = _wait(incus, incus.change_instance_state(
                target.scope, target.owner, name, "stop", timeout=30, force=True),
                f"stop {name}")
            if outcome != "succeeded":
                return outcome, f"{message}; not deleted"
        return _wait(incus, incus.delete_instance(target.scope, target.owner, name),
                     f"delete {name}")
    return _act(principal, project, name, "delete", run, only_unmanaged=True)


def create_snapshot(project: str, name: str, snapshot: str, principal: str) -> dict:
    if not SNAPSHOT_NAME.match(snapshot or ""):
        raise ProblemDetailError(422, "Snapshot name",
                                 "Letters, digits, '.', '_' and '-', at most 63 characters.")

    def run(incus, target):
        return _wait(incus, incus.create_snapshot(target.scope, target.owner, name, snapshot),
                     f"snapshot {name}/{snapshot}")
    return _act(principal, project, name, "snapshot", run, detail=snapshot)


def restore_snapshot(project: str, name: str, snapshot: str, confirm: str | None,
                     principal: str) -> dict:
    _confirm(name, confirm)

    def run(incus, target):
        return _wait(incus, incus.restore_snapshot(target.scope, target.owner, name, snapshot),
                     f"restore {name}/{snapshot}")
    return _act(principal, project, name, "restore", run, detail=snapshot)


def delete_snapshot(project: str, name: str, snapshot: str, principal: str) -> dict:
    def run(incus, target):
        return _wait(incus, incus.delete_snapshot(target.scope, target.owner, name, snapshot),
                     f"delete snapshot {name}/{snapshot}")
    return _act(principal, project, name, "snapshot-delete", run, detail=snapshot)


def _stopped(target: Target, what: str) -> None:
    if target.data.get("status") != "Stopped":
        raise ProblemDetailError(409, "Stop the instance first",
                                 f"Incus {what} only a stopped instance.")


def _new_name(incus, new_name: str) -> None:
    """Valid, and free in every project, like a stack's derived names (CLAUDE.md)."""
    if not isinstance(new_name, str) or not NAME.match(new_name):
        raise ProblemDetailError(422, "Instance name",
                                 "Lowercase letters, digits and '-', starting with a letter, at "
                                 "most 63.")
    if any(i.get("name") == new_name for i in incus.list_instances(incus.all_projects())):
        raise ProblemDetailError(409, "Name taken", f"An instance named {new_name} exists.")


def _member(incus, project: str, member: str):
    try:
        return incus.scope(project, member)
    except ScopeError as error:
        raise ProblemDetailError(422, "No such member", str(error)) from None


def rename(project: str, name: str, new_name: str, principal: str) -> dict:
    def run(incus, target):
        _stopped(target, "renames")
        _new_name(incus, new_name)
        return _wait(incus, incus.rename_instance(target.scope, target.owner, name, new_name),
                     f"rename {name} to {new_name}")
    return _act(principal, project, name, "rename", run, detail=f"to {new_name}",
                only_unmanaged=True)


def move(project: str, name: str, member: str, principal: str) -> dict:
    """To another member, stopped, with its snapshots: a cold migration."""
    def run(incus, target):
        _stopped(target, "moves")
        if member == target.data.get("location"):
            raise ProblemDetailError(422, "Already there", f"{name} is on {member}.")
        destination = _member(incus, project, member)
        return _wait(incus, incus.move_instance(target.scope, target.owner, name, destination),
                     f"move {name} to {member}")
    return _act(principal, project, name, "move", run, detail=f"to {member}",
                only_unmanaged=True)


def copy(project: str, name: str, new_name: str, member: str | None, principal: str) -> dict:
    """A new unmanaged instance with the same config and disk, without the snapshots."""
    def run(incus, target):
        _new_name(incus, new_name)
        destination = _member(incus, project, member or target.data.get("location"))
        return _wait(incus, incus.copy_instance(target.scope, name, new_name, destination),
                     f"copy {name} to {new_name}")
    where = f" on {member}" if member else ""
    return _act(principal, project, name, "copy", run, detail=f"to {new_name}{where}",
                only_unmanaged=True)


def rebuild(project: str, name: str, image: dict, confirm: str | None, principal: str) -> dict:
    """A fresh root disk from `image` (the manifest's image field). Config, devices and
    attached volumes stay; everything written on the root disk is lost."""
    _confirm(name, confirm)
    problems = [e.message for e in image_validator().iter_errors(image)]
    if problems:
        raise ProblemDetailError(422, "Image", "; ".join(problems))
    label = image.get("oci") or image.get("incus")

    def run(incus, target):
        _stopped(target, "rebuilds")
        return _wait(incus, incus.rebuild_instance(target.scope, target.owner, name,
                                                   image_source(image)),
                     f"rebuild {name} from {label}")
    return _act(principal, project, name, "rebuild", run, detail=label, only_unmanaged=True)


def image_validator() -> Draft202012Validator:
    """The manifest's own image field (ADR 0004): `{incus: images:debian/13}` or `{oci: ...}`."""
    schema = manifest.schema()
    return Draft202012Validator({"$defs": schema["$defs"],
                                 **schema["$defs"]["service"]["properties"]["image"]})


def create_backup(project: str, name: str, backup: str, hours: int, principal: str) -> dict:
    """A tarball kept on the member for `hours`, then deleted by Incus. Managed or not: it reads
    the instance, it changes nothing."""
    if not SNAPSHOT_NAME.match(backup or ""):
        raise ProblemDetailError(422, "Backup name",
                                 "Letters, digits, '.', '_' and '-', at most 63 characters.")
    if not isinstance(hours, int) or not 1 <= hours <= BACKUP_HOURS:
        raise ProblemDetailError(422, "Expiry", f"Between 1 and {BACKUP_HOURS} hours.")
    expires_at = (datetime.now(UTC) + timedelta(hours=hours)).isoformat()

    def run(incus, target):
        return _wait(incus, incus.create_backup(target.scope, target.owner, name, backup,
                                                expires_at=expires_at),
                     f"backup {name}/{backup}")
    return _act(principal, project, name, "backup", run, detail=f"{backup}, {hours} h")


def delete_backup(project: str, name: str, backup: str, principal: str) -> dict:
    def run(incus, target):
        return _wait(incus, incus.delete_backup(target.scope, target.owner, name, backup),
                     f"delete backup {name}/{backup}")
    return _act(principal, project, name, "backup-delete", run, detail=backup)


def export_backup(project: str, name: str, backup: str, principal: str):
    """The backup's bytes as they arrive from Incus, and their length when Incus gives it. The
    client stays open until the last chunk is sent."""
    if not SNAPSHOT_NAME.match(backup or ""):
        raise ProblemDetailError(404, "No such backup", "Not a backup name.")
    stack = ExitStack()
    try:
        incus = stack.enter_context(_incus())
        target = _target(incus, project, name)
        try:
            response = incus.export_backup(target.scope, name, backup)
        except NotFound:
            raise ProblemDetailError(404, "No such backup", f"{name} has no {backup}.") from None
        except IncusError as error:
            raise ProblemDetailError(422, "Incus refused", error.message) from None
        stack.callback(response.close)
    except BaseException:
        stack.close()
        raise
    _record(principal, project, name, target, "backup-download", "succeeded",
            "download started", backup)

    def chunks():
        with stack:
            yield from response.iter_bytes(1 << 20)
    return chunks(), response.headers.get("content-length")


def record(principal: str, project: str, name: str, action: str, outcome: str,
           message: str = "") -> None:
    """For the terminal, which runs outside `_act`."""
    _record(principal, project, name, None, action, outcome, message)
