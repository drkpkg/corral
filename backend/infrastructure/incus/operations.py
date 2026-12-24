"""
Incus operations and their outcomes.

Measured 2026-10-12 (lab/README.md, PLAN 0.7, lab/incus-api-probe.py):
* `GET .../wait?timeout=N` answers HTTP 200 with a `Success` envelope even when the operation is
  still running. Only `metadata.status` says whether it finished.
* A finished operation is gone after 5 to 8 s, and an `incusd` restart drops a running one; both
  answer 404. That is VANISHED: unknown, never failed (ADR 0002, ADR 0005).
"""

from dataclasses import dataclass, field
from enum import Enum

# What Incus calls the operation of a command it runs in an instance.
EXEC = "Executing command"


class Outcome(Enum):
    SUCCESS = "success"
    FAILURE = "failure"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"   # still running when the wait ended; authorises nothing
    VANISHED = "vanished"     # Incus no longer knows it; settle by observing the object

    @property
    def settled(self) -> bool:
        """Whether Incus said how it ended. TIMED_OUT and VANISHED mean nobody knows yet."""
        return self in (Outcome.SUCCESS, Outcome.FAILURE, Outcome.CANCELLED)


@dataclass(frozen=True)
class Operation:
    """An async operation Incus accepted. The dispatcher records `id` before waiting (ADR 0002)."""

    id: str
    path: str
    description: str = ""
    resources: dict = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)    # an interactive exec's websocket secrets
    location: str = ""                              # its member, for one read from a list

    @property
    def is_exec(self) -> bool:
        """A command in an instance: it lasts as long as the command does, cannot be cancelled, and
        ends when the instance stops."""
        return self.description == EXEC


@dataclass(frozen=True)
class OperationResult:
    operation: Operation
    outcome: Outcome
    error: str = ""
    metadata: dict = field(default_factory=dict)


_STATUS = {"Success": Outcome.SUCCESS, "Failure": Outcome.FAILURE, "Cancelled": Outcome.CANCELLED}


def outcome_of(status: str) -> Outcome:
    return _STATUS.get(status, Outcome.TIMED_OUT)
