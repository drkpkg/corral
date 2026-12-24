"""
What a stack's manifest declares about its backups (`spec.backups`, docs/manifest.md), and what
a plan says of it. Nothing in Incus is made from it: applying the revision is what changes the
schedule, the target and the retention that corral follows (domains/backups/clock.py).

It reads models only. The stack domain's planner asks it, so it cannot ask that domain's service.
"""

import shlex
from dataclasses import dataclass

from domains.backups import copying
from domains.backups.models import RecoveryKey, Target
from domains.stacks.models import Stack, StackRevision
from infrastructure.database import db

_SHOWN = 160                    # characters of a `pre` command in a note or a step's summary


@dataclass(frozen=True)
class Declared:
    schedule: str
    target: str
    retention: dict             # daily, weekly, monthly: those given
    pre: tuple[dict, ...]       # service, exec, timeout
    check_schedule: str
    restore: bool               # the check starts a copy of the stack, instead of only reading
    before_delete: bool         # a last backup, at the level of the check, before a delete
    accept_unknown_spool: bool
    volumes: tuple[str, ...]

    @property
    def level(self) -> str:
        """What the scheduled check brings a backup to."""
        return "verified" if self.restore else "readable"


def marked_volumes(normalized: dict) -> list[str]:
    """The volumes marked `backup: true`."""
    return [name for name, volume in (normalized["spec"].get("volumes") or {}).items()
            if volume.get("backup")]


def read(normalized: dict) -> Declared | None:
    backups = normalized["spec"].get("backups")
    if backups is None:
        return None
    verify = backups["verify"]      # of a revision from before step 5 it has only the schedule
    return Declared(backups["schedule"], backups["target"], dict(backups["retention"]),
                    tuple(backups.get("pre") or ()), verify["schedule"],
                    verify.get("restore", False), verify.get("beforeDelete", True),
                    verify.get("acceptUnknownSpool", False), tuple(marked_volumes(normalized)))


def every_applied() -> dict[str, tuple[Stack, Declared]]:
    """stack id -> (the stack, what its applied revision declares), for each live stack whose
    applied revision declares backups."""
    rows = db.session.execute(
        db.select(Stack, StackRevision.normalized)
        .join(StackRevision, db.and_(StackRevision.stack_id == Stack.id,
                                     StackRevision.number == Stack.applied_revision))
        .filter(Stack.status != "deleted").order_by(Stack.name))
    found = ((stack, read(normalized)) for stack, normalized in rows)
    return {stack.id: (stack, declared) for stack, declared in found if declared}


def applied_manifest(stack: Stack) -> dict | None:
    return db.session.execute(db.select(StackRevision.normalized).filter_by(
        stack_id=stack.id, number=stack.applied_revision)).scalar_one_or_none()


def applied(stack: Stack) -> Declared | None:
    normalized = applied_manifest(stack)
    return read(normalized) if normalized else None


def users() -> dict[str, list[str]]:
    """target name -> the stacks whose applied manifest names it."""
    found: dict[str, list[str]] = {}
    for stack, declared in every_applied().values():
        found.setdefault(declared.target, []).append(stack.name)
    return found


# -- what a plan says -----------------------------------------------------------------------------
# A note is part of what the plan's hash covers, so it holds nothing that time alone changes, such
# as the next run.

def _kept(retention: dict) -> str:
    return ", ".join(f"{period} {retention[period]}" for period in ("daily", "weekly", "monthly")
                     if period in retention)


def _summary(declared: Declared) -> str:
    return (f"`{declared.schedule}` to {declared.target}, keeps {_kept(declared.retention)}, "
            f"{'starts a copy from the newest' if declared.restore else 'reads the newest back'} "
            f"`{declared.check_schedule}`, volumes {', '.join(declared.volumes)}, "
            f"{'a' if declared.before_delete else 'no'} last backup before a delete")


def command_text(command: dict) -> str:
    """On one line and short: a `pre` command may be a script."""
    text = " ".join(shlex.join(command["exec"]).split())
    return text if len(text) <= _SHOWN else f"{text[:_SHOWN]}..."


def _commands(declared: Declared) -> list[str]:
    return [f"backups: pre runs in {c['service']}: {command_text(c)} (at most {c['timeout']})"
            for c in declared.pre]


def _copy_notes(normalized: dict) -> list[str]:
    copy = copying.of(normalized, normalized["metadata"]["name"])
    if copy.problems:
        return [f"backups.verify.restore: this stack cannot be copied in isolation "
                f"({'; '.join(copy.problems)}), so its backups are read back and stay at readable"]
    return [f"backups.verify.restore: the temporary copy is made without: "
            f"{'; '.join(copy.dropped)}"]


def plan(stack: Stack, normalized: dict) -> tuple[list[str], list[str]]:
    """(problems, notes) of applying this revision."""
    new, old = read(normalized), applied(stack)
    if new is None:
        return [], [] if old is None else [
            f"backups: no backup is taken on a schedule any more; the ones on {old.target} stay "
            f"until an admin deletes them"]
    problems = []
    if db.session.execute(db.select(Target.id).filter_by(name=new.target)).first() is None:
        problems.append(f"spec.backups.target: no backup target {new.target!r}")
    elif db.session.execute(db.select(RecoveryKey.id).filter(
            RecoveryKey.downloaded_at.is_not(None))).first() is None:
        problems.append("spec.backups: the recovery key was not downloaded yet, and without it "
                        "the backups could not be read if corral's database were lost. An admin "
                        "downloads it from the backups page")
    notes = [f"backups: {_summary(new)}", *_commands(new),
             *(_copy_notes(normalized) if new.restore else ())]
    if old is not None and old != new:
        notes.append(f"backups were: {_summary(old)}" + (
            f", pre {len(old.pre)} command(s)" if old.pre != new.pre else ""))
    return problems, notes
