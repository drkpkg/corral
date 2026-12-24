"""The time zone of corral's host, in which the schedules of backups are written (ADR 0020)."""

import logging
import os
from collections.abc import Iterator
from pathlib import Path
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)

_LOCALTIME = "/etc/localtime"
_TIMEZONE = "/etc/timezone"


def _names() -> Iterator[str]:
    yield os.environ.get("TZ", "").removeprefix(":")
    # The link's own path: a running process keeps the zone it started with, and this one
    # changes as soon as an admin changes it (lab/README.md, "Schedule, `pre` and prune for
    # backups").
    yield os.path.realpath(_LOCALTIME).partition("/zoneinfo/")[2]
    try:
        yield Path(_TIMEZONE).read_text().strip()
    except (OSError, UnicodeDecodeError):
        pass


def zone() -> ZoneInfo:
    """Read again on every call. UTC when the host does not name its zone."""
    for name in _names():
        if name:
            try:
                return ZoneInfo(name)
            except (OSError, ValueError, KeyError):
                log.debug("%r is not a time zone", name)
    return ZoneInfo("UTC")
