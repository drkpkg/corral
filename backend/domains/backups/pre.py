"""
`spec.backups.pre`: a command in one of the stack's instances before its volumes are frozen (ADR
0020, "Taking one"), such as the dump of a database.

Incus cannot cancel a recorded exec, and its command outlives corral's wait and corral's worker
(lab/README.md, "Schedule, `pre` and prune for backups"). So the command runs under the
instance's own `timeout`, and only that ends it. An operation Incus has forgotten has lost its
exit code: the command is run again, and may meet its first run.
"""

from domains.backups.models import Backup
from domains.operations.dispatcher import (
    StepContext,
    StepResult,
    failed,
    outcome_result,
    succeeded,
    unknown,
)
from domains.stacks.actions import Action
from infrastructure.database import db
from infrastructure.incus import IncusError, IncusUnreachable, Outcome, Owner

GRACE = 10                      # seconds between `timeout`'s TERM and its KILL
_MARGIN = 60                    # for Incus to say so, and for corral to read what was printed
_READ = 16 * 1024               # bytes of each stream that are read, before anything is hidden
_KEPT = 1800                    # characters of each that an error keeps
_STREAMS = (("2", "stderr"), ("1", "stdout"))
# `timeout` gives 124, or 137 when it had to kill. busybox gives 143 or 137. A command that
# something else killed gives the last two as well.
_KILLED = (137, 143)


def step_timeout(limit: int) -> int:
    return limit + GRACE + _MARGIN


def _reason(code: int | None, error: str, ran: float, limit: int) -> str:
    if code == 124 or (code in _KILLED and ran >= limit):
        return f"it did not end in {limit} s and was stopped"
    if code == 127:
        return ("a command was not found (corral runs it under `timeout`, which the image has "
                "to have)")
    if code is None or code == 126:
        return error or "Incus did not say how it ended"
    return f"it ended with code {code}"


def _printed(ctx: StepContext, scope, logs: dict) -> str:
    said = ""
    for number, name in _STREAMS:
        if logs.get(number):
            text = ctx.incus.exec_log(scope, logs[number], limit=_READ)
            text = ctx.redacted_end(text, _KEPT, cut=len(text.encode()) >= _READ).strip()
            said += f"\n{name}:\n{text}" if text else ""
    return said


def run_pre(ctx: StepContext) -> StepResult:
    params, limit = ctx.step.params, ctx.step.params["limit"]
    name, what = params["name"], f"the command in {params['service']}"
    backup = db.session.get(Backup, ctx.extras["backup"])
    scope = ctx.incus.scope(params["project"], target=params["member"])
    owner = Owner(backup.stack_id, backup.revision, service=params["service"])
    budget = limit + GRACE + _MARGIN / 2
    result = None
    if ctx.previous_operation:
        result = ctx.wait_recorded(ctx.previous_operation, budget)
    if result is None or result.outcome is Outcome.VANISHED:
        result = ctx.wait(ctx.incus.exec(scope, owner, name, [
            "timeout", "-k", str(GRACE), str(limit), *params["exec"]]), budget)
    if result.outcome is Outcome.VANISHED:
        return unknown(f"{what}: Incus no longer knows how it ended")
    if result.outcome is Outcome.TIMED_OUT:
        return outcome_result(result, what)
    ran = ctx.step.timeout_seconds - ctx.remaining()
    code, logs = result.metadata.get("return"), result.metadata.get("output") or {}
    passed = result.outcome is Outcome.SUCCESS and code == 0
    said = ""
    try:
        if not passed:
            said = _printed(ctx, scope, logs)
        for path in logs.values():          # Incus keeps them in the instance's own volume
            ctx.incus.delete_exec_log(scope, owner, name, path)
    except (IncusError, IncusUnreachable) as error:
        said = said or f"\nwhat it printed could not be read or removed: {error}"
    if passed:
        return succeeded(f"{what} ended with code 0{said}")
    return failed(f"{what}: {_reason(code, result.error, ran, limit)}{said}")


ACTION = Action("run-pre", step_timeout(600), run_pre)
