"""Which backups are kept, and which snapshots belong to none (ADR 0020). No database."""

from datetime import UTC, datetime, timedelta

import pytest

from domains.backups.port import Snapshot
from domains.backups.retention import Candidate, Record, expired, leftovers

NOON = datetime(2027, 3, 31, 12, tzinfo=UTC)        # a Wednesday
A, B = "0b0e8c51-6d6e-4c0c-9a57-1d2f7a3c9e01", "0b0e8c51-6d6e-4c0c-9a57-1d2f7a3c9e02"


def taken(*days_ago, **values):
    """One backup of each day, named by how many days ago it was taken."""
    return [Candidate(**{"id": str(days), "taken": NOON - timedelta(days=days),
                         "at": NOON - timedelta(days=days), "scheduled": True,
                         "level": "stored", "used": False, **values}) for days in days_ago]


def kept(candidates, policy):
    gone = expired(candidates, policy)
    return [c.id for c in candidates if c.id not in gone]


@pytest.mark.parametrize("policy, expected", [
    ({"daily": 3}, ["0", "1", "2"]),
    # Weeks run from Monday: Wednesday 31, Sunday 28, Sunday 21.
    ({"weekly": 3}, ["0", "3", "10"]),
    ({"monthly": 2}, ["0", "31"]),
    ({"daily": 2, "weekly": 2, "monthly": 2}, ["0", "1", "3", "31"]),
    ({"daily": 100}, [str(day) for day in range(40)]),
])
def test_the_newest_of_each_period_is_kept(policy, expected):
    assert kept(taken(*range(40)), policy) == expected


def test_a_period_without_a_backup_takes_no_place():
    assert kept(taken(0, 5, 9, 20), {"daily": 3}) == ["0", "5", "9"]


def test_two_of_one_day_count_once_by_their_due_time():
    """The second was due yesterday, and taken today because the `long` queue was busy."""
    today, late, before = taken(0, 0, 2)
    late = Candidate(**{**vars(late), "id": "late", "taken": NOON - timedelta(hours=3),
                        "at": NOON - timedelta(days=1)})
    assert kept([today, late, before], {"daily": 2}) == ["0", "late"]
    late = Candidate(**{**vars(late), "at": NOON - timedelta(hours=3)})
    assert kept([today, late, before], {"daily": 2}) == ["0", "2"]


def test_the_newest_is_kept_whatever_the_policy():
    assert kept(taken(0, 1), {}) == ["0"]
    assert expired([], {"daily": 1}) == []


def test_the_newest_that_was_read_back_is_kept():
    candidates = [*taken(0, 1), *taken(2, 3, level="readable"), *taken(4)]
    assert kept(candidates, {"daily": 1}) == kept(candidates, {}) == ["0", "2"]
    candidates += taken(5, 6, level="verified")
    assert kept(candidates, {"daily": 1}) == ["0", "5"]


def test_one_by_hand_is_neither_counted_nor_let_go():
    candidates = [*taken(0, 1), *taken(2, scheduled=False), *taken(3, 4)]
    assert kept(candidates, {"daily": 3}) == ["0", "1", "2", "3"]
    # It is still the newest, and then it is what is kept of the newest.
    assert kept([*taken(0, scheduled=False), *taken(1, 2)], {}) == ["0"]


def test_one_that_is_in_use_is_kept():
    assert kept([*taken(0, 1), *taken(2, used=True), *taken(3)], {"daily": 1}) == ["0", "2"]


# -- snapshots of no backup -----------------------------------------------------------------------

def snapshots(*names, backup=A):
    return [Snapshot(name, ("shop", backup, "description" if name.startswith("d") else "pgdata"))
            for name in names]


def record(*named, completed=True, running=False):
    return Record(completed=completed, running=running, named=frozenset(named))


@pytest.mark.parametrize("found, records, expected", [
    # Whole, and as its record names it.
    (snapshots("v", "d"), {A: record("v", "d")}, []),
    # Its volume was stored twice: the step was killed and run again.
    (snapshots("v", "again", "d"), {A: record("v", "d")}, ["again"]),
    # One it names is not there: nothing is concluded from that.
    (snapshots("again", "d"), {A: record("v", "d")}, []),
    # It is being taken, and its record names nothing yet.
    (snapshots("v"), {A: record(completed=False, running=True)}, []),
    # It failed after it had stored something.
    (snapshots("v"), {A: record(completed=False)}, ["v"]),
    (snapshots("v"), {A: record("v", completed=False)}, ["v"]),
    # corral has no record of it, and it never came to its description.
    (snapshots("v"), {}, ["v"]),
    # The same, and it is whole: corral's database may be an old copy.
    (snapshots("v", "d"), {}, []),
    # Each backup by itself.
    ([*snapshots("v", "d"), *snapshots("w", backup=B)], {A: record("v", "d")}, ["w"]),
    # Of somebody else, who uses the same repository.
    ([Snapshot("x", ("laptop",)), Snapshot("y", ())], {}, []),
])
def test_only_what_no_backup_needs_is_let_go(found, records, expected):
    assert leftovers(found, records) == expected
