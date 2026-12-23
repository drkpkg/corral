"""
What earlier operations proved. A check (a ready probe, a published route) is settled only by a
step that succeeded: when the last one failed, is unknown or was skipped, the check is still
missing, and the next plan runs it again even if there is nothing left to build.
"""

from domains.operations.models import Operation, OperationStep
from infrastructure.database import db


def proven(stack_id: str, action: str, target: str, **params) -> bool:
    """Did the newest `action` step on `target`, with these params, succeed?"""
    steps = db.session.execute(
        db.select(OperationStep).join(Operation, Operation.id == OperationStep.operation_id)
        .filter(Operation.stack_id == stack_id, OperationStep.action == action,
                OperationStep.target == target)
        .order_by(OperationStep.id.desc())).scalars()
    for step in steps:
        if all(step.params.get(key) == value for key, value in params.items()):
            return step.status == "succeeded"
    return False
