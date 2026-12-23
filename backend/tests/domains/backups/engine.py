"""A backup engine that keeps what it is given in memory, for the tests whose subject is what
corral does around a backup. The real one (infrastructure/restic.py) takes about a second for
every call and three for a new repository."""

import io
import uuid
from contextlib import contextmanager

from domains.backups.port import EngineError, Stored


class Target:
    """Where the engines of one test keep things. `down`: it does not answer, which a reader
    learns at the end of a read that gave nothing. `spoil`: a function of a volume's archive
    that says what a read of it gives instead, and the read ends well all the same, as an
    engine would that did not check what it gave."""

    def __init__(self):
        self.down = False
        self.spoil = None
        self.repositories: dict = {}

    def engine(self, target, stack, recovery_key) -> "MemoryEngine":
        return MemoryEngine(self, self.repositories.setdefault((target.id, stack.id), {}))


class MemoryEngine:
    """`BackupEngine`, with the two things the real one promises a reader: content that was not
    stored is an error, and so is content that was not read to its end."""

    def __init__(self, target: Target, kept: dict):
        self._target, self._kept = target, kept

    def _reach(self) -> None:
        if self._target.down:
            raise EngineError("the target did not answer")

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        pass

    def store(self, name, tags, write, timeout) -> Stored:
        self._reach()
        content = io.BytesIO()
        write(content)
        stored = uuid.uuid4().hex
        self._kept[stored] = (name, content.getvalue())
        return Stored(stored, len(content.getvalue()))

    @contextmanager
    def read(self, stored, name, timeout):
        if self._target.down:
            # As restic does: nothing comes, and it says why only when it ends.
            yield io.BytesIO(b"")
            self._reach()
        if self._kept.get(stored, (None,))[0] != name:
            raise EngineError(f"{name} is not in the repository")
        content = self._kept[stored][1]
        if self._target.spoil is not None and name.endswith(".tar"):
            content = self._target.spoil(content)
        stream = io.BytesIO(content)
        yield stream
        if stream.read(1):
            raise EngineError(f"{name} was not read to its end")
