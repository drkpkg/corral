"""
The one dispatcher (ADR 0005, "Rules carried over from OSaaS operations").

* It alone sets a step to RUNNING and clears its previous result, and it alone records the Incus
  operation a step waits for (`StepContext.wait`), committed before the wait starts. A worker
  that dies mid-wait leaves the operation's id behind for the next one (ADR 0002).
* Every action type states its timeout (domains/stacks/actions.py), and the wait uses it.
* A step that timed out, or whose Incus operation vanished without the object settling it, is
  `unknown`. It authorises nothing: no delete, no rollback. The operation stops there.
* A step after one that did not succeed is `skipped`, and an operation with a skipped step is
  never `completed`.
* Steps converge, so running an operation again (a worker restart) redoes only what is not done.
* Errors are redacted before they are stored: a secret value that appears in one is replaced.
"""

import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime

from domains.operations import runner
from domains.operations.models import Operation, OperationStep
from infrastructure.database import db
from infrastructure.incus import (
    IncusError,
    IncusUnreachable,
    OperationResult,
    Outcome,
    OwnershipError,
    ScopeError,
)
from infrastructure.incus import Operation as IncusOperation

log = logging.getLogger(__name__)

SUCCEEDED, FAILED, UNKNOWN = "succeeded", "failed", "unknown"


@dataclass(frozen=True)
class StepResult:
    status: str        # succeeded | failed | unknown
    detail: str = ""


def succeeded(detail: str = "") -> StepResult:
    return StepResult(SUCCEEDED, detail)


def failed(detail: str) -> StepResult:
    return StepResult(FAILED, detail)


def unknown(detail: str) -> StepResult:
    return StepResult(UNKNOWN, detail)


def _now():
    return datetime.now(UTC)


class StepContext:
    """What a handler gets. `wait` is the dispatcher's: it records the Incus operation on the step
    and commits, then waits with the step's timeout."""

    def __init__(self, step: OperationStep, incus, extras: dict, previous_operation: str | None,
                 secrets=()):
        self.step = step
        self.incus = incus
        self.extras = extras
        self.previous_operation = previous_operation   # recorded by an earlier, interrupted run
        self.deadline = time.monotonic() + step.timeout_seconds
        self._secrets = [value for value in secrets if value]

    def remaining(self) -> float:
        return max(0.0, self.deadline - time.monotonic())

    def redact(self, text: str) -> str:
        """For what a step stores by itself. The dispatcher redacts the step's result."""
        return _redact(text, self._secrets)

    def redacted_end(self, text: str, length: int, cut: bool) -> str:
        """The last `length` characters of a text, shortened only once no secret is left in it.
        `cut`: it had already lost its beginning. A secret cut there no longer looks like one,
        so what could be the rest of one goes."""
        if cut:
            text = text.lstrip("\ufffd")    # half a character, where the bytes were cut
            text = text[max((size for value in self._secrets
                             for size in range(1, min(len(value), len(text)) + 1)
                             if text.startswith(value[-size:])), default=0):]
        return self.redact(text)[-length:]

    def wait(self, operation: IncusOperation, timeout: float | None = None) -> OperationResult:
        self.step.incus_operation = operation.path or operation.id
        db.session.commit()
        budget = self.remaining() if timeout is None else min(timeout, self.remaining())
        return self.incus.wait(operation, max(1.0, budget))

    def wait_recorded(self, path: str, timeout: float | None = None) -> OperationResult:
        """Wait again on an operation an earlier run recorded."""
        operation = IncusOperation(id=path.rsplit("/", 1)[-1], path=path)
        return self.wait(operation, timeout)


def outcome_result(result: OperationResult, what: str) -> StepResult | None:
    """SUCCESS → succeeded, FAILURE/CANCELLED → failed, TIMED_OUT → unknown. VANISHED → None:
    the handler settles it by observing the object."""
    if result.outcome is Outcome.SUCCESS:
        return succeeded(what)
    if result.outcome in (Outcome.FAILURE, Outcome.CANCELLED):
        return failed(f"{what}: {result.error or result.outcome.value}")
    if result.outcome is Outcome.TIMED_OUT:
        return unknown(f"{what}: still running when the step's time ran out; nothing is "
                       f"concluded from it")
    return None


def _redact(text: str, secrets: list[str]) -> str:
    for value in sorted(secrets, key=len, reverse=True):
        if value:
            text = text.replace(value, "***")
    return text


def run(operation_id: int, *, actions: dict, incus, extras: dict, settle, secrets=()) -> str:
    """Run every step of an operation that is not done yet, in order. Returns its status.
    `settle(operation)` is called once the operation's status is final, and what follows it is
    opened with it (`runner.advance`), so a worker that dies here leaves it to be resumed."""
    operation = db.session.get(Operation, operation_id)
    if operation is None or operation.status not in ("pending", "running"):
        return operation.status if operation else "missing"
    operation.status = "running"
    operation.started_at = operation.started_at or _now()
    db.session.commit()

    steps = db.session.execute(
        db.select(OperationStep).filter_by(operation_id=operation.id)
        .order_by(OperationStep.position)).scalars().all()
    stopped_by = None
    for step in steps:
        if step.status == SUCCEEDED:
            continue
        if stopped_by is not None:
            step.status = "skipped"
            step.detail = f"not run: step {stopped_by.position + 1} {stopped_by.status}"
            continue
        action = actions[step.action]
        previous = step.incus_operation
        step.status = "running"           # the dispatcher, and only the dispatcher, does this
        step.detail = None
        step.incus_operation = None
        step.started_at = _now()
        step.finished_at = None
        db.session.commit()
        try:
            result = action.run(StepContext(step, incus, extras, previous, secrets))
        except OwnershipError as error:
            result = failed(f"refused by the ownership guard: {error}")
        except ScopeError as error:
            result = failed(str(error))
        except IncusUnreachable as error:
            result = unknown(str(error))
        except IncusError as error:
            result = failed(str(error))
        except Exception as error:   # noqa: BLE001 - a bug must settle the step, not hang it
            log.exception("step %s (%s) raised", step.id, step.action)
            result = unknown(f"internal error ({type(error).__name__}); see the server log")
        step.status = result.status
        step.detail = _redact(result.detail, list(secrets))[:4000]
        step.finished_at = _now()
        db.session.commit()
        if result.status != SUCCEEDED:
            stopped_by = step

    if stopped_by is None:
        operation.status = "completed"
    else:
        operation.status = "failed" if stopped_by.status == FAILED else "unknown"
        operation.error = f"step {stopped_by.position + 1} ({stopped_by.summary}): " \
                          f"{stopped_by.detail}"
    operation.finished_at = _now()
    settle(operation)
    runner.advance(operation)
    db.session.commit()
    return operation.status
