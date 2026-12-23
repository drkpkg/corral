"""
Restoring a backup into a stack (ADR 0020, "Restore" and "As built: step 3").

It is a plan like any other (ADR 0005): what it would do is computed and stored with a hash,
read by a person, and applied only if the hash still matches. Applying it is two operations that
both hold the stack. `restore-import` reads the volumes from the backup into new volumes while
the stack runs, on the `long` queue. `restore` then stops the services that mount them, puts the
new volumes in place of the current ones, which are kept, and starts the services again.

A restore that did not finish is continued by a new plan under the same id. It imports nothing
that is already imported. `restore-clear` deletes the volumes a restore kept, or left.
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from domains.backups import description, restore_actions, restore_plan, targets
from domains.backups import service as backups
from domains.backups.models import Backup, Restore, Target
from domains.backups.port import EngineError
from domains.backups.restore_plan import ACCEPT_SPOOL, IMPORT, SAME, SET, SWAP, Asked
from domains.cluster.connection import incus_for, registered_cluster
from domains.cluster.sizes import parse_size
from domains.operations import dispatcher, runner
from domains.operations.models import OPEN, Operation, OperationStep
from domains.stacks import planner
from domains.stacks import service as stacks
from domains.stacks.models import Plan, Stack
from infrastructure.database import db
from shared.encryption import decrypt
from shared.problem_details import ProblemDetailError

UNFINISHED = ("failed", "unknown")
_READ_TIMEOUT = 60                  # the description: one small file


def _now():
    return datetime.now(UTC)


def _refuse(title: str, detail: str, status: int = 409, **extra) -> ProblemDetailError:
    return ProblemDetailError(status, title, detail, **extra)


def open_operation(restore_id: str) -> Operation | None:
    return db.session.execute(db.select(Operation).filter(
        Operation.restore_id == restore_id, Operation.status.in_(OPEN))
        .order_by(Operation.id).limit(1)).scalar_one_or_none()


def latest(stack_id: str) -> Restore | None:
    """The stack's newest restore. Only that one is continued: an older one would put its
    backup over what a later restore put in place."""
    return db.session.execute(db.select(Restore).filter_by(stack_id=stack_id).order_by(
        Restore.created_at.desc(), Restore.id).limit(1)).scalar_one_or_none()


def continuable(restore: Restore, newest: Restore) -> bool:
    return (restore.status in UNFINISHED and newest.id == restore.id
            and open_operation(restore.id) is None)


def unplaced(stack_id: str, restore_id: str) -> list[str]:
    """The stack's volumes that this restore, the stack's latest, has not recorded as in place.
    What such a restore kept is not deleted until it is continued: the last write of its swap
    may be done and its answer lost. An older restore is never continued, and waits for none."""
    newest = latest(stack_id)
    if newest is None or newest.id != restore_id:
        return []
    return [v["to"] for v in newest.volumes if not v.get("placed")]


# -- what is asked for ----------------------------------------------------------------------------

@dataclass(frozen=True)
class _Source:
    """Where a restore reads from: the backup, its stack and its target, with the key."""
    backup: Backup
    stack: Stack
    target: Target
    recovery_key: str

    def repository(self):
        return backups.repository(self.target, self.stack, self.recovery_key)

    def described(self) -> description.Described:
        with self.repository() as repository:
            return description.read(repository, self.backup, self.recovery_key, _READ_TIMEOUT)

    def credentials(self) -> list[str]:
        return targets.credentials(self.target)


def _source(backup: Backup) -> _Source:
    key = backups.recovery_key_row()
    if key is None:
        raise _refuse("No recovery key", "This corral has no recovery key, and a backup's "
                      "secrets are read with it.")
    return _Source(backup, db.session.get(Stack, backup.stack_id),
                   db.session.get(Target, backup.target_id), decrypt(key.key_encrypted))


def _read(source: _Source) -> description.Described:
    """The backup's description, from the target. A plan is never built on one that could not
    be read."""
    try:
        return source.described()
    except EngineError as error:
        raise _refuse("Backup could not be read", f"The description of backup "
                      f"{source.backup.id} could not be read from {source.target.name}, and "
                      f"nothing is concluded from that: {error}", 503) from None
    except description.Unusable as error:
        raise _refuse("Description does not match", f"What {source.target.name} holds as the "
                      f"description of backup {source.backup.id} is not what was stored: "
                      f"{error}.") from None


def _map_revision(stack: Stack):
    """The revision a volume map is read against: the applied one, or the latest when the stack
    was never applied."""
    if not stack.latest_revision:
        raise _refuse("No revision", f"{stack.name} has no manifest yet, so no volume to "
                      f"restore into. Store one first.")
    return stacks.revision_of(stack, stack.applied_revision or stack.latest_revision)


def _declared(revision) -> dict:
    return revision.normalized["spec"].get("volumes") or {}


def _bytes(size) -> int:
    return parse_size(size) if size else 0


def map_problems(held: list[dict], declared: dict, wanted: dict) -> list[str]:
    """Why this map of backup volumes to the stack's volumes cannot be used. `held` is the
    backup's volumes, each with its name and size."""
    problems = [f"volume {v['name']} of the backup is not mapped: every volume of a backup is "
                f"restored" for v in held if v["name"] not in wanted]
    names = [v["name"] for v in held]
    problems += [f"the backup has no volume {name}" for name in sorted(wanted, key=str)
                 if name not in names]
    taken: dict[str, list[str]] = {}
    for volume in held:
        to = wanted.get(volume["name"])
        if to is None:
            continue
        if not isinstance(to, str) or to not in declared:
            problems.append(f"{volume['name']}: the stack declares no volume {to}")
            continue
        taken.setdefault(to, []).append(volume["name"])
        if _bytes(declared[to].get("size")) < _bytes(volume.get("size")):
            problems.append(
                f"{volume['name']}: volume {to} is {declared[to].get('size')}, smaller than "
                f"the {volume.get('size')} of the backup's")
    problems += [f"{' and '.join(sources)} both go to volume {to}"
                 for to, sources in sorted(taken.items()) if len(sources) > 1]
    return problems


def _backup_section(source: _Source, stack: Stack, digest: str) -> dict:
    backup = source.backup
    return {"id": backup.id, "stack": source.stack.name, "target": source.target.name,
            "status": backup.status, "revision": backup.revision,
            "created_at": backup.created_at.isoformat(),
            "same_stack": backup.stack_id == stack.id, "description": digest}


def _secrets(source: _Source, stack: Stack, revision,
             described: description.Described) -> list[dict]:
    declared = sorted(revision.normalized["spec"].get("secrets") or {})
    return restore_plan.secret_states(declared, stacks.secret_values(stack.id),
                                      described.secrets, source.backup.stack_id == stack.id)


def _backup_notes(source: _Source, stack: Stack, revision) -> list[str]:
    backup, notes = source.backup, []
    if backup.check_error:
        notes.append(f"the last check of this backup did not end well: {backup.check_error}")
    if backup.stack_id == stack.id and backup.revision != revision.number:
        notes.append(f"the backup was taken at revision {backup.revision}, and the stack is at "
                     f"revision {revision.number}: the data goes back, the manifest does not")
    return notes


def _ask_new(stack: Stack, restore_id: str, request: "_Request") -> tuple:
    backup_id, wanted = request.backup, request.volumes
    backup = db.session.get(Backup, backup_id)
    if backup is None:
        raise _refuse("No such backup", f"No backup {backup_id}.", 404)
    refusal = backups.not_restorable(backup)
    if refusal:
        raise _refuse("Not a complete backup", refusal)
    source = _source(backup)
    revision = _map_revision(stack)
    problems = map_problems(backup.volumes, _declared(revision), wanted)
    if problems:
        raise _refuse("Invalid volume map", f"{len(problems)} problem(s)", 422,
                      problems=problems)
    described = _read(source)
    volumes = [{"from": v["name"], "to": wanted[v["name"]], "backup_size": v["size"],
                "bytes": v["bytes"], "stored": v["stored"], "sha256": v["sha256"],
                "idmap": v["idmap"]} for v in backup.volumes]
    return Asked(restore=restore_id, continues=False, same_stack=backup.stack_id == stack.id,
                 backup=_backup_section(source, stack, described.digest), volumes=volumes,
                 secrets=_secrets(source, stack, revision, described),
                 notes=_backup_notes(source, stack, revision), resume=_owed(stack.id),
                 accept_spool=request.accept_spool), revision


def _waits(restore_id: str, index: int) -> str | None:
    """The Incus operation the last import of this volume waited on, when that import did not
    end well: the plan that continues looks at it first."""
    steps = db.session.execute(
        db.select(OperationStep).join(Operation, Operation.id == OperationStep.operation_id)
        .filter(Operation.restore_id == restore_id, OperationStep.action == "import-volume")
        .order_by(OperationStep.id.desc())).scalars()
    last = next((s for s in steps if (s.params or {}).get("index") == index), None)
    return last.incus_operation if last is not None and last.status != "succeeded" else None


_RAN = ("succeeded", "failed", "unknown")


def _stopped(restore_id: str) -> frozenset[str]:
    """The instances this restore's operations stopped, or may have."""
    return frozenset(db.session.execute(
        db.select(OperationStep.target)
        .join(Operation, Operation.id == OperationStep.operation_id)
        .filter(Operation.restore_id == restore_id, OperationStep.action == "stop-instance",
                OperationStep.status.in_(_RAN))).scalars())


def _owed(stack_id: str) -> frozenset[str]:
    """The stack's instances that a restore stopped, or may have, and that no operation has
    started since. Whichever restore plan comes next starts and probes them: once it is applied
    it is the stack's latest, and the restore that stopped them is never continued."""
    steps = db.session.execute(
        db.select(OperationStep.target, OperationStep.action, OperationStep.status,
                  Operation.restore_id)
        .join(Operation, Operation.id == OperationStep.operation_id)
        .filter(Operation.stack_id == stack_id,
                OperationStep.action.in_(("stop-instance", "start-instance")))
        .order_by(Operation.id, OperationStep.position)).all()
    owed = set()
    for target, action, status, restore_id in steps:
        if action == "start-instance" and status == "succeeded":
            owed.discard(target)
        elif action == "stop-instance" and restore_id is not None and status in _RAN:
            owed.add(target)
    return frozenset(owed)


def _ask_continue(stack: Stack, request: "_Request") -> tuple:
    restore_id = request.continues
    restore = db.session.get(Restore, restore_id)
    if restore is None:
        raise _refuse("No such restore", f"No restore {restore_id}.", 404)
    if restore.stack_id != stack.id:
        raise _refuse("Nothing to continue", f"Restore {restore_id} is of another stack.")
    if restore.status not in UNFINISHED or open_operation(restore_id) is not None:
        raise _refuse("Nothing to continue", f"Restore {restore_id} is {restore.status}.")
    newest = latest(stack.id)
    if newest.id != restore.id:
        raise _refuse("Nothing to continue", f"Restore {newest.id} of {stack.name} came after "
                      f"restore {restore_id}, and only a stack's latest restore is continued.")
    revision = _map_revision(stack)
    held = [{"name": v["from"], "size": v["backup_size"]} for v in restore.volumes]
    problems = map_problems(held, _declared(revision),
                            {v["from"]: v["to"] for v in restore.volumes})
    if problems:
        raise _refuse("Invalid volume map", "The stack's volumes changed since this restore "
                      "began.", 422, problems=problems)
    before = db.session.get(Plan, restore.plan_id).document
    backup = db.session.get(Backup, restore.backup_id) if restore.backup_id else None
    to_import = [v["from"] for v in restore.volumes if not v.get("imported")]
    # A secret this restore set, and nobody since, has the backup's value already.
    done = {row.name for row in stacks.secret_rows(stack)
            if row.set_by == restore_actions.set_by(restore_id)}
    to_set = [s["name"] for s in before["secrets"] if s["state"] == SET and s["name"] not in done]
    if to_import or to_set:
        # Only then is the backup read again: a swap that was cut is finished without it.
        if backup is None:
            raise _refuse("Not a complete backup", f"The record of this restore's backup is "
                          f"gone, and it still has to read {', '.join(to_import + to_set)} "
                          f"from it.")
        refusal = backups.not_restorable(backup)
        if refusal:
            raise _refuse("Not a complete backup", refusal)
        source = _source(backup)
        described = _read(source)
        section = _backup_section(source, stack, described.digest)
        secrets = _secrets(source, stack, revision, described)
        notes = _backup_notes(source, stack, revision)
    else:
        section, notes = before["backup"], []
        secrets = [{**s, "state": SAME} if s["state"] == SET else s for s in before["secrets"]]
    volumes = [{
        "from": v["from"], "to": v["to"], "backup_size": v["backup_size"], "bytes": v["bytes"],
        "stored": v["stored"], "sha256": v["sha256"], "idmap": v["idmap"],
        "imported": bool(v.get("imported")), "placed": bool(v.get("placed")),
        # What is not imported yet starts over from what the stack holds now.
        "mode": v["mode"] if v.get("imported") else None,
        "waits": None if v.get("imported") else _waits(restore_id, index),
    } for index, v in enumerate(restore.volumes)]
    # What a plan of this restore was allowed holds for the plan that continues it: its first,
    # which imports every volume, or its last. The archives and the member are the same.
    allowed = [before, getattr(db.session.get(Plan, restore_id), "document", None) or {}]
    accepted = any((document.get("spool") or {}).get("accepted") for document in allowed)
    return Asked(restore=restore_id, continues=True, same_stack=section["same_stack"],
                 backup=section, volumes=volumes, secrets=secrets, notes=notes,
                 resume=_stopped(restore_id) | _owed(stack.id),
                 accept_spool=request.accept_spool or accepted), revision


@dataclass(frozen=True)
class _Request:
    backup: str | None = None
    volumes: dict = field(default_factory=dict)
    continues: str | None = None
    accept_spool: bool = False          # go on without knowing the room Incus spools in


def _request(body) -> _Request:
    if not isinstance(body, dict):
        raise _refuse("Expected a JSON object", "", 400)
    accept = body.get(ACCEPT_SPOOL) is True
    if isinstance(body.get("continue"), str) and "backup" not in body:
        return _Request(continues=body["continue"], accept_spool=accept)
    if isinstance(body.get("backup"), str) and isinstance(body.get("volumes"), dict) \
            and "continue" not in body:
        return _Request(backup=body["backup"], volumes=body["volumes"], accept_spool=accept)
    raise _refuse("Missing fields", "backup (a backup's id) and volumes (each of its volumes "
                  "and the stack's volume it goes to), or continue (a restore's id)", 422)


def _of_plan(plan: Plan) -> _Request:
    document = plan.document
    accept = bool((document.get("spool") or {}).get("accepted"))
    if document["continues"]:
        return _Request(continues=document["continues"], accept_spool=accept)
    return _Request(backup=document["backup"]["id"], accept_spool=accept,
                    volumes={v["from"]: v["to"] for v in document["volumes"]})


def _compute(stack: Stack, request: _Request, restore_id: str) -> tuple:
    """(the plan, what was asked). Reads the database, the backup's description and Incus."""
    if stack.role:
        # Its volumes hold what corral itself wrote there (the ingress's CA and certificates).
        raise planner.PlanRefused([f"{stack.name} is a stack corral runs for itself, and is not "
                                   f"restored into"])
    if request.continues:
        asked, revision = _ask_continue(stack, request)
    else:
        asked, revision = _ask_new(stack, restore_id, request)
    cluster = registered_cluster()
    with incus_for(cluster) as incus:
        result = restore_plan.plan_restore(
            incus, cluster, stack, revision, asked,
            {row.name for row in stacks.secret_rows(stack) if row.value_encrypted})
    return result, asked


# -- plans ----------------------------------------------------------------------------------------

def _store(stack: Stack, kind: str, result: planner.PlanResult, principal: str,
           plan_id: str | None = None) -> Plan:
    plan = Plan(id=plan_id or str(uuid.uuid4()), stack_id=stack.id, kind=kind, member=result.member,
                document=result.document, hash=result.hash, created_by=principal,
                revision=result.document.get("revision"))
    db.session.add(plan)
    db.session.commit()
    return plan


def make_plan(stack_name: str, body, principal: str) -> Plan:
    request = _request(body)
    stack = stacks.get_stack(stack_name)
    # A new restore is named after its plan, so every name it derives is known from here on.
    plan_id = str(uuid.uuid4())
    try:
        result, _ = _compute(stack, request, plan_id)
    except planner.PlanRefused as error:
        # With what was read of the room Incus spools in, when it got that far: a request that
        # accepts an unknown there is the caller's to offer, and it is not read from a sentence.
        spool = getattr(error, "spool", None)
        raise _refuse("Plan refused", f"{len(error.problems)} problem(s)",
                      problems=error.problems, **({"spool": spool} if spool else {})) from None
    return _store(stack, "restore", result, principal, plan_id)


def make_clear_plan(stack_name: str, restore_id: str, principal: str) -> Plan:
    """A plan that deletes what restore `restore_id` kept of the stack, or left."""
    stack = stacks.get_stack(stack_name)
    runner.refuse_if_open(stack)
    try:
        result = _clear(stack, restore_id)
    except planner.PlanRefused as error:
        raise _refuse("Plan refused", f"{len(error.problems)} problem(s)",
                      problems=error.problems) from None
    return _store(stack, "restore-clear", result, principal)


def _clear(stack: Stack, restore_id: str) -> planner.PlanResult:
    """Raises PlanRefused, as `_compute` does."""
    with incus_for(registered_cluster()) as incus:
        try:
            return restore_plan.plan_clear(incus, stack, restore_id,
                                           unplaced(stack.id, restore_id))
        except restore_plan.NothingLeft:
            raise _refuse("Nothing to delete", f"Incus holds no volume of {stack.name} that "
                          f"restore {restore_id} kept or left.") from None


# -- apply ----------------------------------------------------------------------------------------

_STALE = ("The backup, the stack's secrets or what Incus holds changed since this plan was "
          "made. Plan again and read it (ADR 0005).")


def apply_plan(plan_id: str, principal: str) -> Operation:
    plan = db.session.get(Plan, plan_id)
    if plan is None:
        raise _refuse("No such plan", f"No plan {plan_id}.", 404)
    stack = db.session.execute(db.select(Stack).filter_by(id=plan.stack_id)
                               .with_for_update()).scalar_one()
    if plan.status != "ready":
        raise _refuse("Plan not ready", f"This plan is {plan.status}.")
    if stack.status == "deleted":
        raise _refuse("Stack deleted", f"{stack.name} was deleted.")
    runner.refuse_if_open(stack)
    clears = plan.kind == "restore-clear"
    try:
        again, asked = (_clear(stack, plan.document["restore"]), None) if clears \
            else _compute(stack, _of_plan(plan), plan.id)
    except (planner.PlanRefused, ProblemDetailError) as error:
        if isinstance(error, ProblemDetailError) and error.status >= 500:
            raise                   # the backup could not be read: nothing is concluded
        plan.status = "stale"
        db.session.commit()
        problems = error.problems if isinstance(error, planner.PlanRefused) \
            else [f"{error.title}: {error.detail}", *error.extra.get("problems", [])]
        raise _refuse("Plan refused now", "What the plan was made from changed; plan again.",
                      problems=problems) from None
    if again.hash != plan.hash:
        plan.status = "stale"
        db.session.commit()
        raise _refuse("Plan is stale", _STALE)
    refusal = None if clears else _backup_refused(plan)
    if refusal:
        plan.status = "stale"
        db.session.commit()
        raise _refuse("Plan refused now", "What the plan was made from changed; plan again.",
                      problems=[f"Not a complete backup: {refusal}"])
    operation = _open_clear(stack, plan, principal) if clears \
        else _open_restore(stack, plan, asked, principal)
    plan.status = "applied"
    db.session.commit()
    operation_id = operation.id
    runner.queue(operation)
    # An inline job (tests) ends by removing the session; read the operation afresh.
    return db.session.get(Operation, operation_id)


def _open(kind: str, stack_id: str, restore_id: str | None, plan_id: str | None,
          actions: list[dict], principal: str) -> Operation:
    operation = Operation(stack_id=stack_id, plan_id=plan_id, restore_id=restore_id, kind=kind,
                          created_by=principal)
    db.session.add(operation)
    db.session.flush()
    runner.add_steps(operation, actions)
    return operation


def _phase(plan: Plan, phase: str) -> list[dict]:
    return [a for a in plan.document["actions"] if a["phase"] == phase]


def _open_clear(stack: Stack, plan: Plan, principal: str) -> Operation:
    # An operation names a restore only when corral has a record of it.
    known = db.session.get(Restore, plan.document["restore"])
    return _open("restore-clear", stack.id, known.id if known else None, plan.id,
                 plan.document["actions"], principal)


def _backup_refused(plan: Plan) -> str | None:
    """Why the backup can no longer be read from, when this plan still has to. Its record stays
    locked until the restore is recorded: retention and a deletion lock it too, and after that
    they see the restore that needs it (domains/backups/usage.py)."""
    backup = db.session.execute(
        db.select(Backup).filter_by(id=plan.document["backup"]["id"]).with_for_update()
        .execution_options(populate_existing=True)).scalar_one_or_none()
    if not _phase(plan, IMPORT) and not any(s["state"] == SET
                                            for s in plan.document["secrets"]):
        return None
    return backups.not_restorable(backup) if backup else "its record is gone"


def _open_restore(stack: Stack, plan: Plan, asked: Asked, principal: str) -> Operation:
    document = plan.document
    recorded = db.session.get(Backup, document["backup"]["id"]) is not None
    restore = db.session.get(Restore, document["restore"])
    first = restore is None
    if first:
        restore = Restore(id=document["restore"], stack_id=stack.id, volumes=[],
                          status_before=stack.status, created_by=principal)
    restore.status_at_apply = stack.status
    placed = {v["to"]: bool(v.get("placed")) for v in restore.volumes}
    restore.backup_id = document["backup"]["id"] if recorded else None
    restore.plan_id, restore.revision = plan.id, plan.revision
    restore.status, restore.error, restore.finished_at = "running", None, None
    restore.volumes = [{**volume, "project": document["project"], "member": document["member"],
                        "idmap": entry["idmap"], "placed": placed.get(volume["to"], False)}
                       for volume, entry in zip(document["volumes"], asked.volumes, strict=True)]
    restore.secrets = [s["name"] for s in document["secrets"] if s["state"] == SET]
    if first:
        db.session.add(restore)
    db.session.flush()
    if not stack.member:
        stack.member = plan.member          # picked once, as a first apply does (ADR 0008)
    stack.status = "restoring"
    imports = _phase(plan, IMPORT)
    if imports:
        return _open("restore-import", stack.id, restore.id, plan.id, imports, principal)
    return _open("restore", stack.id, restore.id, plan.id, _phase(plan, SWAP), principal)


# -- running and settling -------------------------------------------------------------------------

def _end(restore: Restore | None, operation: Operation) -> None:
    if restore is not None:
        restore.status, restore.error = operation.status, operation.error
        restore.finished_at = _now()


def _after_import(operation: Operation, stack: Stack, restore: Restore) -> None:
    if operation.status == "completed":
        # In the same transaction, so a worker that dies here leaves it to be resumed.
        _open("restore", stack.id, restore.id, None,
              _phase(db.session.get(Plan, restore.plan_id), SWAP), operation.created_by)
        return
    _end(restore, operation)
    # Nothing of the stack changed, so it is what it was when this plan was applied: as the
    # restore's earlier swap left it, or as whatever came after that did.
    stack.status = restore.status_at_apply


def _after_swap(operation: Operation, stack: Stack, restore: Restore) -> None:
    _end(restore, operation)
    if operation.status != "completed":
        stack.status = operation.status
        return
    restore.error = None
    # Restored into before its first apply, a stack is still to be applied.
    stack.status = "active" if stack.applied_revision is not None else restore.status_before


def _after_clear(operation: Operation, stack: Stack, restore: Restore | None) -> None:
    """The stack's status is not this operation's to say: its volumes in use did not change."""


_SETTLE = {"restore-import": _after_import, "restore": _after_swap,
           "restore-clear": _after_clear}


def settle(operation: Operation) -> None:
    restore = db.session.get(Restore, operation.restore_id) if operation.restore_id else None
    _SETTLE[operation.kind](operation, db.session.get(Stack, operation.stack_id), restore)


def run_operation(operation_id: int) -> str:
    """The job (domains/operations/runner.py)."""
    operation = db.session.get(Operation, operation_id)
    if operation is None:
        return "missing"
    with runner.held(operation_id) as ours:
        if not ours:
            return "locked"
        try:
            status = _run(operation)
            following = open_operation(operation.restore_id) if operation.restore_id else None
            if following is not None and following.id > operation_id:
                runner.queue(following)
            return status
        finally:
            db.session.remove()


class _Once:
    """One read of the backup's description for a whole operation. A read that failed is not
    tried again: its values could then reach an error that was not told to hide them."""

    def __init__(self, source: _Source):
        self._source, self._result = source, None

    def __call__(self) -> description.Described:
        if self._result is None:
            try:
                self._result = self._source.described()
            except (EngineError, description.Unusable) as error:
                self._result = error
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


def _gone():
    raise EngineError("the record of this restore's backup is gone")


def _unread(error: Exception):
    """In place of the repository when the backup's description could not be read: its secrets
    are then not among what an error hides, so nothing else of it is read either."""
    def refuse():
        raise EngineError(f"the backup's description could not be read, and nothing else of "
                          f"the backup is read without it: {error}")
    return refuse


def _run(operation: Operation) -> str:
    stack = db.session.get(Stack, operation.stack_id)
    restore = db.session.get(Restore, operation.restore_id) if operation.restore_id else None
    plan = db.session.get(Plan, operation.plan_id or restore.plan_id)
    hidden = stacks.every_secret_value(stack.id)
    extras = {
        "stack": stack.id, "restore": plan.document["restore"],
        "revision": plan.revision or stack.applied_revision or stack.latest_revision,
        "secrets": lambda: stacks.secret_values(stack.id),
    }
    backup = db.session.get(Backup, restore.backup_id) if restore and restore.backup_id else None
    extras["repository"] = extras["described"] = _gone
    if backup is not None and operation.kind != "restore-clear":
        source = _source(backup)
        extras.update(recovery_key=source.recovery_key, repository=source.repository,
                      described=_Once(source))
        hidden += [*source.credentials(), source.recovery_key]
        # The backup's secrets are hidden too wherever the backup is read anyway. A swap that
        # sets none does not read it: it has to end with the target down.
        sets = db.session.execute(db.select(OperationStep.id).filter_by(
            operation_id=operation.id, action="set-secrets").limit(1)).scalar()
        if operation.kind == "restore-import" or sets is not None:
            try:
                hidden += list(extras["described"]().secrets.values())
            except (EngineError, description.Unusable) as error:
                # `set-secrets` fails on the same error, and so does an import that reads.
                extras["repository"] = _unread(error)
    with incus_for(registered_cluster()) as incus:
        return dispatcher.run(operation.id, actions=restore_actions.ACTIONS, incus=incus,
                              extras=extras, settle=settle, secrets=hidden)
