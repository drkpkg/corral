"""
What the backup domain needs from outside (ADR 0020): a place that stores files, with an adapter
per kind in `infrastructure/targets/`, and a tool that keeps backups there,
`infrastructure/restic.py`.

Paths are relative to the target's prefix. Files are small (restic keeps them under about
20 MB), so a file is bytes in memory.
"""

import re
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import BinaryIO, Protocol

_PATH = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]*(/[A-Za-z0-9_-][A-Za-z0-9._-]*)*")


class TargetError(Exception):
    """The target refused, or could not be reached. The text never holds a credential."""


class MissingFile(TargetError):
    """The target answered, and there is no such file."""


@dataclass(frozen=True)
class Entry:
    path: str
    size: int


@dataclass(frozen=True)
class Field:
    """One setting of a kind of target. A secret one is stored and never returned."""
    name: str
    type: str = "text"                  # text | number | boolean | pem
    required: bool = True
    secret: bool = False
    default: str | int | bool | None = None


@dataclass(frozen=True)
class Swept:
    """What `sweep` found of uploads that never finished."""
    removed: int
    kept: int               # too recent to be a dead one's, or of unknown age


class BackupTarget(Protocol):
    def put(self, path: str, data: bytes) -> None:
        """Store the file, replacing one of that name. It is visible only once complete."""

    def get(self, path: str, start: int = 0, length: int | None = None) -> bytes:
        """The file, or `length` bytes of it from `start`. Raises MissingFile."""

    def size(self, path: str) -> int:
        """Raises MissingFile."""

    def list(self, directory: str) -> Iterator[Entry]:
        """Every file under the directory, at any depth. A directory that does not exist has
        none; one that cannot be read raises."""

    def delete(self, path: str) -> None:
        """A file that is not there is already deleted."""

    def sweep(self, older_than: float, timeout: float) -> Swept:
        """Remove what uploads that were cut left under the prefix, when it is older than this
        many seconds by the target's own clock. `list` does not show it. Raises when it takes
        longer than `timeout`."""

    def close(self) -> None: ...


def clean_path(path: str) -> str:
    if not _PATH.fullmatch(path):
        raise ValueError(f"not a target path: {path!r}")
    return path


class EngineError(Exception):
    """The backup tool failed, or its target did. The text never holds a credential. It says
    nothing of what is kept there, unless it is one of the two below."""


class Damaged(EngineError):
    """The target answered, and what it keeps is not what was stored."""


class NoRepository(EngineError):
    """The target answered, and there is no repository."""


@dataclass(frozen=True)
class Stored:
    id: str                 # what `read` takes
    added: int              # bytes sent to the target


@dataclass(frozen=True)
class Snapshot:
    """One thing the repository keeps, with the tags it was stored with."""
    id: str
    tags: tuple[str, ...]


class BackupEngine(Protocol):
    """How backups are kept on a target: the strategy (ADR 0020). Used as a context manager."""

    def store(self, name: str, tags: list[str], write: Callable[[BinaryIO], None],
              timeout: float, *, new: bool) -> Stored:
        """`write` puts the content in the stream it is given. If it raises, nothing is kept and
        the exception goes on. Where there is no repository one is made when `new`, and
        otherwise NoRepository is raised."""

    def read(self, stored: str, name: str, timeout: float) -> AbstractContextManager[BinaryIO]:
        """The content, checked against its hashes as it is read. Leaving the context after
        reading all of it raises Damaged if anything did not match, and another EngineError if
        that could not be known."""

    def snapshots(self, timeout: float) -> list[Snapshot]:
        """All it keeps. Raises NoRepository."""

    def forget(self, stored: list[str], timeout: float) -> None:
        """Stop keeping these. One that is not there is already forgotten. The space comes back
        with `prune`. Raises NoRepository."""

    def prune(self, timeout: float) -> int:
        """Remove the data that nothing kept refers to. Returns the bytes freed: none where
        there is no repository."""
