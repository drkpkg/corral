"""
Each step: detect, show what it would do, confirm, apply, detect again (ADR 0010).

A detection is `present`, `absent` (with actions to take), `unknown` (stops: unknown is never
treated as absent) or `refused` (stops, saying why). After applying, the step must detect as
`present`, or setup stops. Steps converge: a second run finds everything present and changes
nothing.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from corral_setup.ui import Abort


@dataclass
class Action:
    describe: str
    apply: Callable[[], None]


@dataclass
class Finding:
    status: str                  # present | absent | unknown | refused
    summary: str
    actions: list[Action] = field(default_factory=list)
    record: dict = field(default_factory=dict)   # what setup.json keeps (no secrets)


class Step:
    name = "step"

    def detect(self, ctx) -> Finding:
        raise NotImplementedError


def run_steps(steps, ctx, console) -> dict:
    record = {}
    for step in steps:
        console.say(f"\n== {step.name}")
        finding = step.detect(ctx)
        console.say(f"   {finding.status}: {finding.summary}")
        if finding.status in ("unknown", "refused"):
            raise Abort(f"{step.name}: {finding.summary}")
        if finding.status == "absent":
            for action in finding.actions:
                console.say(f"   - {action.describe}")
            if not console.confirm(f"apply_{step.name}", f"apply these to {step.name}?",
                                   default=True):
                raise Abort(f"{step.name}: not applied")
            for action in finding.actions:
                console.say(f"   ... {action.describe}")
                action.apply()
            finding = step.detect(ctx)
            if finding.status != "present":
                raise Abort(f"{step.name}: still {finding.status} after applying: "
                            f"{finding.summary}")
            console.say(f"   present: {finding.summary}")
        record[step.name] = {"summary": finding.summary, **finding.record}
    return record
