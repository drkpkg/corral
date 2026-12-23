"""
Which backups are kept (ADR 0020, "Schedule and retention"), and which snapshots of a repository
belong to none. Only decisions: domains/backups/upkeep_actions.py carries them out.

A backup taken by hand is neither counted nor forgotten: an admin deletes it by hand.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from domains.backups.port import Snapshot

LEVELS = ("stored", "readable", "verified")
DESCRIPTION_TAG = "description"

_BUCKETS = {
    "daily": lambda at: at.date(),
    "weekly": lambda at: at.isocalendar()[:2],
    "monthly": lambda at: (at.year, at.month),
}


@dataclass(frozen=True)
class Candidate:
    """A completed backup."""
    id: str
    taken: datetime
    at: datetime                # its due time, or when it was taken, in the host's time zone
    scheduled: bool
    level: str
    used: bool                  # an operation or a restore still needs it


def expired(candidates: Iterable[Candidate], policy: dict) -> list[str]:
    """The backups that `policy` (daily, weekly, monthly) no longer keeps. The newest of all and
    the newest of the highest level reached are always kept."""
    newest_first = sorted(candidates, key=lambda c: c.taken, reverse=True)
    if not newest_first:
        return []
    kept = {newest_first[0].id}
    highest = max(LEVELS.index(c.level) for c in newest_first)
    kept.add(next(c.id for c in newest_first if LEVELS.index(c.level) == highest))
    for period, bucket_of in _BUCKETS.items():
        filled = set()
        for candidate in newest_first:
            if len(filled) == policy.get(period, 0):
                break
            bucket = bucket_of(candidate.at)
            if candidate.scheduled and bucket not in filled:
                filled.add(bucket)
                kept.add(candidate.id)
    return [c.id for c in newest_first if c.scheduled and not c.used and c.id not in kept]


@dataclass(frozen=True)
class Record:
    """What corral knows of a backup whose snapshots are in the repository."""
    completed: bool
    running: bool
    named: frozenset[str]       # its snapshots, description included


def backup_of(snapshot: Snapshot) -> str | None:
    for tag in snapshot.tags:
        try:
            return str(uuid.UUID(tag))
        except ValueError:
            continue
    return None


def leftovers(snapshots: Iterable[Snapshot], records: dict[str, Record]) -> list[str]:
    """The snapshots that no backup needs. A backup that is whole there and that corral has no
    record of is kept: corral's database may be an old copy."""
    of_backup: dict[str, list[Snapshot]] = {}
    for snapshot in snapshots:
        backup = backup_of(snapshot)
        if backup is not None:              # otherwise somebody else's
            of_backup.setdefault(backup, []).append(snapshot)
    found = []
    for backup, stored in of_backup.items():
        record = records.get(backup)
        if record is None:
            keeps = any(DESCRIPTION_TAG in s.tags for s in stored)
            named = frozenset()
        else:
            named = record.named if record.completed else frozenset()
            # A step that was killed and run again stored its volume twice. What the backup does
            # not name is let go only once all it names is seen.
            keeps = record.running or not named <= {s.id for s in stored}
        if not keeps:
            found += [s.id for s in stored if s.id not in named]
    return found
