"""
The temporary copies of a stack that corral's records know of (ADR 0020, "As built: step 5"). It
reads models only: domains/backups/verify.py makes them and removes them.
"""

import uuid
from datetime import datetime, timedelta

from domains.backups.models import Verification
from domains.operations.models import OPEN, Operation
from infrastructure.database import db

CLEAR = "verify-clear"
RUNNING, REMOVING, LEFT = "running", "removing", "left"
AGAIN = timedelta(minutes=10)           # before a removal that did not end well is tried again
TOLD = timedelta(hours=1)               # after which the stack says that a copy is left


def new_id() -> str:
    """The copy's identity, known before its record is made: every name it takes is derived from
    it, and they are looked for first."""
    return str(uuid.uuid4())


def current(stack_id: str) -> Verification | None:
    """The copy of this stack that is there, or may be."""
    return db.session.execute(db.select(Verification).filter_by(
        stack_id=stack_id, removed_at=None)).scalar_one_or_none()


def left() -> list[Verification]:
    """Those that nothing uses or removes now."""
    busy = db.select(Operation.verification_id).filter(
        Operation.status.in_(OPEN), Operation.verification_id.is_not(None))
    return db.session.execute(db.select(Verification).filter(
        Verification.removed_at.is_(None), Verification.id.not_in(busy))
        .order_by(Verification.created_at)).scalars().all()


def removals() -> list[int]:
    """The operations that are to remove a copy, or do it now."""
    return db.session.execute(db.select(Operation.id).filter(
        Operation.kind == CLEAR, Operation.status.in_(OPEN)).order_by(Operation.id)
        ).scalars().all()


def last_operation(verification: Verification) -> Operation | None:
    return db.session.execute(db.select(Operation).filter_by(verification_id=verification.id)
                              .order_by(Operation.id.desc()).limit(1)).scalar_one_or_none()


def told(now: datetime) -> dict[str, Verification]:
    """stack id -> its copy, for each that ended over an hour ago and that a removal could not
    remove."""
    tried = db.select(Operation.verification_id).filter(
        Operation.kind == CLEAR, Operation.status.not_in(OPEN))
    return {v.stack_id: v for v in db.session.execute(db.select(Verification).filter(
        Verification.removed_at.is_(None), Verification.finished_at < now - TOLD,
        Verification.id.in_(tried)).order_by(Verification.created_at)).scalars()}


def of_stack(stack_id: str) -> dict | None:
    verification = current(stack_id)
    return describe(verification) if verification else None


def describe(verification: Verification) -> dict:
    last = last_operation(verification)
    working = last is not None and last.status in OPEN
    status = LEFT if not working else REMOVING if last.kind == CLEAR else RUNNING
    return {"id": verification.id, "backup": verification.backup_id,
            "member": verification.member, "status": status,
            "since": verification.created_at.isoformat(),
            "error": last.error if status == LEFT and last else None,
            "operation": last.id if last else None}
