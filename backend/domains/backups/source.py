"""
Where a restore or a verification reads a backup from. The description is read once for a whole
operation, before its first step: it holds the backup's secrets, and until they are known no
error can hide them.
"""

from dataclasses import dataclass

from domains.backups import description, targets
from domains.backups import service as backups
from domains.backups.models import Backup, Target
from domains.backups.port import EngineError
from domains.stacks.models import Stack
from infrastructure.database import db
from shared.encryption import decrypt
from shared.problem_details import ProblemDetailError

_READ_TIMEOUT = 60                  # the description: one small file


@dataclass(frozen=True)
class Source:
    """The backup, its stack and its target, with the key."""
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


def of(backup: Backup) -> Source:
    key = backups.recovery_key_row()
    if key is None:
        raise ProblemDetailError(409, "No recovery key", "This corral has no recovery key, and "
                                 "a backup's secrets are read with it.")
    return Source(backup, db.session.get(Stack, backup.stack_id),
                  db.session.get(Target, backup.target_id), decrypt(key.key_encrypted))


class Once:
    """One read of the backup's description for a whole operation. A read that failed is not
    tried again: its values could then reach an error that was not told to hide them."""

    def __init__(self, source: Source):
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


def unread(error: Exception):
    """In place of the repository when the backup's description could not be read: its secrets
    are then not among what an error hides, so nothing else of it is read either."""
    def refuse():
        raise EngineError(f"the backup's description could not be read, and nothing else of "
                          f"the backup is read without it: {error}")
    return refuse
