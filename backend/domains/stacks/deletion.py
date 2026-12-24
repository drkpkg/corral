"""
Deleting a stack (ADR 0005; ADR 0020, "Delete" and "As built: step 5"). A stack that declares
backups gets a last one, which is brought to the level its manifest asks for, and only then is it
destroyed. A plan asks for less, or for none, only by saying so.

It is a chain of operations, each opened in the transaction that ends the one before: `backup`,
`backup-store`, `backup-check` or `backup-verify`, and `delete`. All of them hold the stack. Until
the first step of `delete` has seen the backup on its target nothing is destroyed, and a chain
that stops before that leaves the stack as it was.
"""

import logging
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

from domains.backups import declared, usage, verify
from domains.backups import service as backups
from domains.backups import source as sources
from domains.backups.models import LEVELS, Backup, Target, at_least
from domains.backups.port import EngineError, NoRepository
from domains.cluster.connection import incus_for, registered_cluster
from domains.cluster.sizes import parse_size
from domains.operations import dispatcher, runner
from domains.operations.dispatcher import StepContext, StepResult, failed, succeeded, unknown
from domains.operations.models import OPEN, Operation, OperationStep
from domains.stacks import names, planner
from domains.stacks import service as stacks
from domains.stacks.actions import ACTIONS, Action
from domains.stacks.models import Plan, Stack, StackDeletion
from domains.stacks.observe import owned_objects
from infrastructure.database import db
from infrastructure.incus import IncusError, IncusUnreachable
from shared.problem_details import ProblemDetailError

log = logging.getLogger(__name__)

NONE, SKIPPED, TAKE, REUSE = "none", "skipped", "take", "reuse"
_ORDER = (NONE, *LEVELS)
ASKABLE = ("readable", "stored", NONE)          # a request's, from the most to the least
_DESTROYS = ("delete-instance", "delete-volume")


def _now():
    return datetime.now(UTC)


# -- what becomes of the data ---------------------------------------------------------------------

@dataclass
class LastBackup:
    """The plan's `last_backup`. `lost`: the volumes that are in no last backup."""
    state: str
    asked: str
    manifest: str
    by: str = "manifest"
    target: str | None = None
    backup: str | None = None
    volumes: list[str] = field(default_factory=list)
    lost: list[str] = field(default_factory=list)
    pre: int = 0


class Refused(planner.PlanRefused):
    """The last backup is what cannot be had. `offers`: the lower levels that could be now."""

    def __init__(self, problems: list[str], asked: str, manifest: str, offers: list[str]):
        super().__init__(problems)
        self.last_backup = {"asked": asked, "manifest": manifest, "offers": offers}


def _manifests(wanted: declared.Declared | None) -> str:
    return wanted.level if wanted and wanted.before_delete else NONE


def _attempted(stack: Stack) -> tuple[int, declared.Declared] | None:
    """(revision, what it declares) of the last one that somebody applied, when its apply did not
    complete and it declares backups. Its services may run and hold data all the same."""
    number = db.session.execute(db.select(Plan.revision).filter(
        Plan.stack_id == stack.id, Plan.kind == "apply", Plan.status == "applied")
        .order_by(Plan.created_at.desc()).limit(1)).scalar()
    if number is None or number == stack.applied_revision:
        return None
    wanted = declared.read(stacks.revision_of(stack, number).normalized)
    return (number, wanted) if wanted else None


def _asks(stack: Stack) -> str:
    """The level the stack's manifest wants its last backup at."""
    wanted = declared.applied(stack)
    attempted = None if wanted else _attempted(stack)
    return _manifests(attempted[1] if attempted else wanted)


def _reusable(stack: Stack, level: str) -> Backup | None:
    """The last backup of the deletion that was cut after it began to destroy. Later ones that
    destroyed nothing change nothing, and an apply or a restore since does."""
    began = db.session.execute(
        db.select(Operation)
        .join(OperationStep, OperationStep.operation_id == Operation.id)
        .filter(Operation.stack_id == stack.id, Operation.deletion_id.is_not(None),
                OperationStep.action.in_(_DESTROYS), OperationStep.started_at.is_not(None))
        .order_by(Operation.id.desc()).limit(1)).scalar_one_or_none()
    if began is None:
        return None
    since = db.session.execute(db.select(Operation.id).filter(
        Operation.stack_id == stack.id, Operation.id > began.id,
        db.or_(Operation.kind == "apply", Operation.restore_id.is_not(None))).limit(1)).first()
    last = db.session.get(StackDeletion, began.deletion_id)
    backup = db.session.get(Backup, last.backup_id) if last.backup_id else None
    return backup if since is None and backup is not None and backup.completed \
        and at_least(backup.status, level) else None


def _largest(incus, stack: Stack, owned: list[dict], marked: tuple[str, ...]) -> int:
    """The bytes of the largest archive a backup would make now: what the volume holds, or its
    whole size when Incus does not measure that."""
    sizes = [0]
    for obj in (o for o in owned if o["kind"] == names.VOLUME and o["volume"] in marked):
        usage_ = incus.volume_state(
            incus.scope(obj["project"], target=obj["member"] or stack.member), obj["pool"],
            "custom", obj["name"]).get("usage") or {}
        sizes.append(usage_.get("used") or parse_size(obj["size"]))
    return max(sizes)


def _problems(incus, stack: Stack, wanted: declared.Declared, owned: list[dict],
              level: str) -> list[str]:
    """Why a last backup cannot be taken now and brought to `level`."""
    problems = backups.refusals(incus, stack, wanted, owned)
    if level == "verified" and not backups.missing_for(stack, wanted, owned):
        problems += verify.blockers(
            incus, stack, declared.applied_manifest(stack),
            _largest(incus, stack, owned, wanted.volumes), wanted.accept_unknown_spool,
            str(uuid.uuid4())).problems
    return problems


def _decide(incus, stack: Stack, wanted: declared.Declared, owned: list[dict],
            level: str) -> tuple[str, Backup | None, list[str]]:
    """(state, the backup to reuse, why there can be none at this level)."""
    if level == NONE:
        return SKIPPED, None, []
    # A service that is still there may have written since that backup was taken. While one is, the
    # old backup does not stand for the data, whatever else is missing.
    services = any(o["kind"] == names.INSTANCE for o in owned)
    missing = backups.missing_for(stack, wanted, owned)
    reused = _reusable(stack, level) if missing and not services else None
    if reused is not None:
        return REUSE, reused, []
    return TAKE, None, _problems(incus, stack, wanted, owned, level)


def _without_one(attempted: tuple[int, declared.Declared] | None, asked: str, manifest: str,
                 volumes: list[str]) -> LastBackup:
    """Of a stack whose applied revision declares no backups: there is nothing to say how one is
    taken. When it is the apply that did not complete, only the request can go on without one."""
    if attempted is None or not volumes:
        return LastBackup(NONE, NONE, NONE, lost=volumes)
    number, wanted = attempted
    if asked != NONE:
        raise Refused([f"revision {number} declares backups and its apply did not complete, so no "
                       f"last backup of {', '.join(volumes)} can be taken. Apply it first, or plan "
                       f"the delete without a last backup"], asked, manifest, [NONE])
    return LastBackup(SKIPPED, NONE, manifest, by="manifest" if manifest == NONE else "plan",
                      target=wanted.target, lost=volumes)


def _last_backup(incus, stack: Stack, owned: list[dict], request: str | None) -> LastBackup:
    wanted, manifest = declared.applied(stack), _asks(stack)
    asked = manifest if request is None else request
    volumes = sorted(o["volume"] or o["name"] for o in owned if o["kind"] == names.VOLUME)
    if wanted is None:
        return _without_one(_attempted(stack), asked, manifest, volumes)
    state, reused, problems = _decide(incus, stack, wanted, owned, asked)
    if problems:
        offers = [level for level in ASKABLE if _ORDER.index(level) < _ORDER.index(asked)
                  and not _decide(incus, stack, wanted, owned, level)[2]]
        raise Refused(problems, asked, manifest, offers)
    kept = {TAKE: list(wanted.volumes), SKIPPED: [],
            REUSE: [v["name"] for v in reused.volumes] if reused else []}[state]
    target = db.session.get(Target, reused.target_id).name if reused else wanted.target
    return LastBackup(
        state, asked, manifest, by="plan" if asked != manifest else "manifest", target=target,
        backup=reused.id if reused else None, volumes=kept,
        lost=[name for name in volumes if name not in kept],
        pre=len(wanted.pre) if state == TAKE else 0)


def _notes(last: LastBackup, wanted: declared.Declared | None) -> list[str]:
    notes = []
    if last.state == TAKE:
        notes += [f"a last backup of {', '.join(last.volumes)} goes to {last.target} and is "
                  f"brought to {last.asked} before anything is destroyed. If any part of that "
                  f"fails, the stack stays as it is",
                  "the services run until then, and what they write once their volumes are frozen "
                  "is not in it",
                  f"{last.target} was not contacted for this plan"]
    elif last.state == REUSE:
        notes.append(f"no new backup is taken: a delete that was cut stored backup {last.backup} "
                     f"on {last.target} before it began to destroy, and no service is left that "
                     f"could have written since")
    elif last.state == SKIPPED:
        notes.append(f"no last backup is taken, because "
                     f"{'this plan' if last.by == 'plan' else 'the manifest'} says so")
    if last.lost:
        notes.append(f"the data of {', '.join(last.lost)} is in no last backup, and is lost")
    if wanted is not None:
        notes.append(f"the backups on {wanted.target} stay there until an admin deletes them")
    return notes


# -- the plan -------------------------------------------------------------------------------------

def _confirmation(last: LastBackup) -> list[dict]:
    return [{"action": CONFIRM.name, "target": last.target,
             "summary": f"  check that the last backup is on {last.target}", "params": {},
             "timeout": CONFIRM.timeout}] if last.state in (TAKE, REUSE) else []


def _compute(incus, stack: Stack, request: str | None) -> planner.PlanResult:
    try:
        last = _last_backup(incus, stack, owned_objects(incus, stack.id), request)
    except (IncusError, IncusUnreachable) as error:
        raise planner.PlanRefused([f"Incus could not be read: {error}"]) from None
    return planner.plan_delete(incus, stack, _notes(last, declared.applied(stack)),
                               _confirmation(last), asdict(last))


def _check_request(stack: Stack, request) -> None:
    if request is None:
        return
    manifest = _asks(stack)
    if request not in ASKABLE:
        why = f"It is one of {', '.join(ASKABLE)}, or left out for what the manifest asks."
    elif _ORDER.index(request) > _ORDER.index(manifest):
        why = f"The manifest asks for {manifest}, and a plan can only ask for less."
    else:
        return
    raise ProblemDetailError(422, "Invalid last_backup", why)


def make_plan(stack_name: str, principal: str, last_backup: str | None = None) -> Plan:
    stack = stacks.get_stack(stack_name)
    _check_request(stack, last_backup)
    with incus_for(registered_cluster()) as incus:
        try:
            result = _compute(incus, stack, last_backup)
        except planner.PlanRefused as error:
            about = {"last_backup": error.last_backup} if isinstance(error, Refused) else {}
            raise ProblemDetailError(409, "Plan refused", f"{len(error.problems)} problem(s)",
                                     problems=error.problems, **about) from None
    plan = Plan(stack_id=stack.id, kind="delete", member=result.member, document=result.document,
                hash=result.hash, created_by=principal)
    db.session.add(plan)
    db.session.commit()
    return plan


def apply_plan(plan_id: str, principal: str) -> Operation:
    plan, stack = stacks.ready_plan(plan_id)
    runner.refuse_if_open(stack, holds_stack=False)         # a backup is being sent or read
    # A plan from before step 5 says nothing of a last backup, and is stale.
    last = plan.document.get("last_backup") or {}
    request = last.get("asked") if last.get("by") == "plan" else None
    stacks.compute_again(plan, lambda incus, cluster: _compute(incus, stack, request))
    deletion = StackDeletion(
        id=plan.id, stack_id=stack.id, backup_id=last["backup"], asked=last["asked"],
        status_before=stack.status, destroying=last["state"] in (NONE, SKIPPED),
        created_by=principal)
    db.session.add(deletion)
    db.session.flush()
    if last["state"] == TAKE:
        target = db.session.execute(db.select(Target).filter_by(name=last["target"])).scalar_one()
        operation = backups.open_backup(stack, target, principal, deletion_id=deletion.id)
        deletion.backup_id = operation.backup_id
    else:
        operation = _open_delete(deletion, plan)
    operation.plan_id = plan.id
    stack.status = "deleting"
    plan.status = "applied"
    db.session.commit()
    operation_id = operation.id
    runner.queue(operation)
    # An inline job (tests) ends by removing the session; read the operation afresh.
    return db.session.get(Operation, operation_id)


# -- the chain ------------------------------------------------------------------------------------

def _open_delete(deletion: StackDeletion, plan: Plan) -> Operation:
    """It names the backup, so nothing else deletes that one meanwhile."""
    operation = Operation(stack_id=deletion.stack_id, backup_id=deletion.backup_id, kind="delete",
                          deletion_id=deletion.id, created_by=deletion.created_by)
    db.session.add(operation)
    db.session.flush()
    runner.add_steps(operation, plan.document["actions"])
    return operation


def _follow(operation: Operation, deletion: StackDeletion) -> None:
    stack = backups.locked_stack(deletion.stack_id)
    about = (stack, deletion.backup_id, deletion.created_by)
    if operation.kind == "backup-store" and deletion.asked == "readable":
        backups.open_check(*about, deletion_id=deletion.id)
        return
    if operation.kind == "backup-store" and deletion.asked == "verified":
        wanted = declared.applied(stack)
        verify.open_verification(*about, wanted is not None and wanted.accept_unknown_spool,
                                 deletion.id)
        return
    level = db.session.get(Backup, deletion.backup_id).status
    if not at_least(level, deletion.asked):
        raise ProblemDetailError(409, "The last backup is not good enough",
                                 f"It is {level}, and {deletion.asked} was asked for.")
    _open_delete(deletion, db.session.get(Plan, deletion.id))


def _stop(deletion: StackDeletion, status: str, error: str | None) -> None:
    """Nothing was destroyed: the stack is what it was."""
    deletion.status, deletion.error, deletion.finished_at = status, error, _now()
    db.session.get(Stack, deletion.stack_id).status = deletion.status_before


def advance(operation: Operation) -> None:
    """Called for each operation of a deletion as it ends (domains/operations/runner.py)."""
    deletion = db.session.get(StackDeletion, operation.deletion_id)
    if operation.kind == "delete":              # the last one: `settle` ends the deletion
        return
    if operation.status != "completed":
        _stop(deletion, operation.status, operation.error)
        return
    if operation.kind == "backup":              # it opened `backup-store` itself
        return
    try:
        with db.session.begin_nested():
            _follow(operation, deletion)
    except ProblemDetailError as error:
        why = "; ".join(error.extra.get("problems") or [error.detail or ""])
        _stop(deletion, "unknown" if error.status == 503 else "failed", f"{error.title}: {why}")
    except Exception as error:   # noqa: BLE001 - the operation ended, whatever comes after it
        log.exception("what follows operation %s could not be opened", operation.id)
        _stop(deletion, "unknown", f"internal error ({type(error).__name__}); see the server log")


# -- destroying -----------------------------------------------------------------------------------

def confirm_last_backup(ctx: StepContext) -> StepResult:
    """The last look before anything is destroyed: the backup is as good as was asked, and its
    target still lists all of it."""
    deletion = db.session.get(StackDeletion, ctx.extras["deletion"])
    backup = db.session.get(Backup, deletion.backup_id) if deletion.backup_id else None
    if backup is None or not backup.completed or not at_least(backup.status, deletion.asked):
        return failed(f"the last backup is {backup.status if backup else 'gone'}, and "
                      f"{deletion.asked} was asked for")
    try:
        with ctx.extras["repository"]() as repository:
            held = {snapshot.id for snapshot in repository.snapshots(ctx.remaining())}
    except NoRepository:
        return failed(usage.GONE)
    except EngineError as error:
        return unknown(f"the last backup could not be looked at: {error}")
    parts = {"its description": backup.description,
             **{f"volume {v['name']}": v["stored"] for v in backup.volumes}}
    missing = [what for what, stored in parts.items() if stored not in held]
    if missing:
        return failed(f"backup {backup.id} is not whole any more: the target does not have "
                      f"{', '.join(missing)}")
    deletion.destroying = True
    return succeeded(f"backup {backup.id} is there, {backup.status}")


CONFIRM = Action("confirm-last-backup", 300, confirm_last_backup)


def settle(operation: Operation) -> None:
    """The stack's status follows its operation (ADR 0005, rule 6), once something of it may be
    gone. Before that it is what it was."""
    stack = db.session.get(Stack, operation.stack_id)
    # None: opened by a corral from before step 5.
    deletion = db.session.get(StackDeletion, operation.deletion_id) \
        if operation.deletion_id else None
    if deletion is not None and operation.status != "completed" and not deletion.destroying:
        _stop(deletion, operation.status, operation.error)
        return
    if deletion is not None:
        deletion.status, deletion.error = operation.status, operation.error
        deletion.finished_at = _now()
    if operation.status != "completed":
        stack.status = operation.status         # failed | unknown
        return
    stack.status = "deleted"                    # the name is free again (ADR 0005, rule 8)
    stack.deleted_at = _now()
    for row in stacks.secret_rows(stack):
        db.session.delete(row)


def run_operation(operation_id: int) -> str:
    """The job (domains/operations/runner.py)."""
    operation = db.session.get(Operation, operation_id)
    if operation is None:
        return "missing"
    with runner.held(operation_id) as ours:
        if not ours:
            return "locked"
        try:
            db.session.refresh(operation)
            if operation.status not in OPEN:
                return operation.status         # queued twice
            return _run(operation)
        finally:
            db.session.remove()


def _run(operation: Operation) -> str:
    stack = db.session.get(Stack, operation.stack_id)
    hidden = stacks.every_secret_value(stack.id)
    extras = {"stack": stack.id, "deletion": operation.deletion_id,
              "revision": stack.applied_revision or stack.latest_revision}
    if operation.backup_id is not None:
        source = sources.of(db.session.get(Backup, operation.backup_id))
        extras["repository"] = source.repository
        hidden += [*source.credentials(), source.recovery_key]
    with incus_for(registered_cluster()) as incus:
        return dispatcher.run(operation.id, actions={**ACTIONS, CONFIRM.name: CONFIRM},
                              incus=incus, extras=extras, settle=settle, secrets=hidden)
