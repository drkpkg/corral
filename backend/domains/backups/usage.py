"""Who still needs a backup: the operations that name it, and the restores that read it. And who
needs a repository to be where it was."""

from domains.backups.models import Backup, Restore
from domains.operations.models import OPEN, Operation
from domains.stacks.models import Stack
from infrastructure.database import db

GONE = ("the target has no repository of this stack, and corral has backups in it. Its disk may "
        "not be mounted, or its settings may name another place")


def repository_expected(stack_id: str, target_id: int) -> bool:
    """Whether corral knows of a whole backup there. A repository that is missing then is not an
    empty one: nothing is concluded of its backups, and none is started in its place."""
    return db.session.execute(db.select(Backup.id).filter(
        Backup.stack_id == stack_id, Backup.target_id == target_id,
        Backup.description.is_not(None)).limit(1)).first() is not None


def readers() -> dict[str, int]:
    """backup id -> the open operation of a restore that reads it."""
    return dict(db.session.execute(
        db.select(Restore.backup_id, db.func.min(Operation.id))
        .join(Operation, Operation.restore_id == Restore.id)
        .filter(Operation.status.in_(OPEN), Restore.backup_id.is_not(None))
        .group_by(Restore.backup_id)).tuples().all())


def needed() -> set[str]:
    """The backups that retention leaves alone: those of `readers`, those an open operation
    names, and the one that a restore which did not finish would be continued from. Only a
    stack's latest restore is continued (domains/backups/restore.py)."""
    named = db.session.execute(db.select(Operation.backup_id).filter(
        Operation.status.in_(OPEN), Operation.backup_id.is_not(None))).scalars()
    latest = db.session.execute(
        db.select(Restore.backup_id, Restore.status)
        .join(Stack, Stack.id == Restore.stack_id).filter(Stack.status != "deleted")
        .distinct(Restore.stack_id)
        .order_by(Restore.stack_id, Restore.created_at.desc(), Restore.id))
    return {*readers(), *named,
            *(backup for backup, status in latest if backup and status != "completed")}
