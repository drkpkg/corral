"""
Which Incus setup installs (ADR 0010). Zabbly's repository keeps only its last few builds, so an
exact pin stops installing a few weeks after it is written. Setup takes the newest build inside
the tested range; when the repository has moved past it, the newest of the same series, and it
asks first.
"""

import re
from dataclasses import dataclass

OLDEST = (7, 5, 1)
NEWEST_TESTED = (7, 8)          # raising it is ADR 0002's "Raising the tested version"
_PACKAGE = re.compile(r"^1:(\d+(?:\.\d+)*)-")
_REPOSITORY = "pkgs.zabbly.com"


@dataclass(frozen=True)
class Build:
    package: str                # the whole apt version, for `incus=<package>`
    version: tuple[int, ...]

    @property
    def tested(self) -> bool:
        return self.version <= NEWEST_TESTED

    @property
    def name(self) -> str:
        return text(self.version)


def text(version: tuple[int, ...]) -> str:
    return ".".join(map(str, version))


def offered(madison: str) -> list[Build]:
    """The repository's builds, from `apt-cache madison incus`, newest first as apt lists them."""
    builds = []
    for line in madison.splitlines():
        columns = [c.strip() for c in line.split("|")]
        found = _PACKAGE.match(columns[1]) if len(columns) == 3 else None
        if found and _REPOSITORY in columns[2]:
            builds.append(Build(columns[1], tuple(int(n) for n in found.group(1).split("."))))
    return builds


def choose(builds: list[Build]) -> Build | None:
    usable = [b for b in builds if b.version >= OLDEST and b.version[0] == NEWEST_TESTED[0]]
    tested = [b for b in usable if b.tested]
    # max() keeps the first of equals: the newest build of one version.
    return max(tested or usable, key=lambda b: b.version, default=None)
