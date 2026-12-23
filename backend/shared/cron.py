"""
Five-field cron expressions, in the wall time of a time zone (ADR 0020, "Schedule and
retention"). Moments go in and come out aware, in UTC.

croniter is given local times without their zone, and each time it finds is placed in the zone
afterwards. Given aware times it runs a repeated hour twice (lab/README.md, "Schedule, `pre` and
prune for backups"). A local time that happens twice is its first one, and one that a change of
clocks skips is the same distance after the change: 02:30 becomes 03:30.
"""

import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, tzinfo

from croniter import croniter

_FIELDS = re.compile(r"[0-9*,/-]+( [0-9*,/-]+){4}")
_START = datetime(2024, 1, 1)
# Placing local times in a zone changes their order around a change of clocks, by its size.
_LARGEST_CHANGE = timedelta(hours=3)


def problem(expression: str) -> str | None:
    """Why it cannot be a schedule, or None. croniter also takes six fields, names and `L`."""
    if not _FIELDS.fullmatch(expression):
        return "expected five fields of digits, *, lists, ranges and steps"
    if not croniter.is_valid(expression):
        return "a field is out of range or cannot be read"
    try:
        croniter(expression, _START).get_next(datetime)
    except ValueError:
        return "it never happens: no such day in those months"
    return None


def _placed(local: Iterator[datetime], zone: tzinfo, wanted) -> list[datetime]:
    """The moments of the first `wanted` local time and of those that a change of clocks could
    have put on its other side."""
    found, first = [], None
    try:
        for time in local:
            if first is not None and abs(time - first) > _LARGEST_CHANGE:
                break
            moment = time.replace(tzinfo=zone).astimezone(UTC)
            if wanted(moment):
                first = first or time
                found.append(moment)
    except ValueError:          # croniter found no more dates
        pass
    return found


def _local(moment: datetime, zone: tzinfo) -> datetime:
    return moment.astimezone(zone).replace(tzinfo=None, microsecond=0)


def next_after(expression: str, moment: datetime, zone: tzinfo) -> datetime | None:
    """The first due time later than `moment`."""
    times = croniter(expression, _local(moment, zone) - _LARGEST_CHANGE)
    return min(_placed(iter(lambda: times.get_next(datetime), None), zone,
                       lambda due: due > moment), default=None)


def latest_until(expression: str, moment: datetime, zone: tzinfo) -> datetime | None:
    """The last due time at or before `moment`."""
    times = croniter(expression, _local(moment, zone) + _LARGEST_CHANGE)
    return max(_placed(iter(lambda: times.get_prev(datetime), None), zone,
                       lambda due: due <= moment), default=None)
