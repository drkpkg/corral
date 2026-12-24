"""A backup engine that keeps what it is given in memory, for the tests whose subject is what
corral does around a backup. The real one (infrastructure/restic.py) takes about a second for
every call and three for a new repository."""

import io
import uuid
from contextlib import contextmanager

from domains.backups.port import Damaged, EngineError, NoRepository, Snapshot, Stored


class Target:
    """Where the engines of one test keep things. `down`: it does not answer, which a reader
    learns at the end of a read that gave nothing. `spoil`: a function of a volume's archive
    that says what a read of it gives instead, and the read ends well all the same, as an
    engine would that did not check what it gave. `cut`: the target stops answering in the
    middle of each volume. `fails`: the methods that raise. `pruned`: the repositories that were
    pruned, as (target's name, stack's name)."""

    def __init__(self):
        self.down = self.cut = False
        self.spoil = None
        self.fails: set[str] = set()
        self.repositories: dict = {}
        self.tags: dict[str, tuple] = {}
        self.pruned: list[tuple] = []

    def kept(self) -> set[str]:
        """The tags of all it keeps, in every repository."""
        return {tag for kept in self.repositories.values() for id_ in kept
                for tag in self.tags[id_]}

    def engine(self, target, stack, recovery_key) -> "MemoryEngine":
        return MemoryEngine(self, (target.id, stack.id), (target.name, stack.name))


class MemoryEngine:
    """`BackupEngine`, with the two things the real one promises a reader: content that was not
    stored is an error, and so is content that was not read to its end."""

    def __init__(self, target: Target, place: tuple, name: tuple):
        self._target, self._place, self._name = target, place, name

    @property
    def _kept(self) -> dict:
        if self._place not in self._target.repositories:
            raise NoRepository("there is no repository there")
        return self._target.repositories[self._place]

    def _reach(self, method: str = "") -> None:
        if self._target.down or method in self._target.fails:
            raise EngineError("the target did not answer")

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        pass

    def store(self, name, tags, write, timeout, *, new) -> Stored:
        self._reach()
        if new:
            self._target.repositories.setdefault(self._place, {})
        kept = self._kept
        content = io.BytesIO()
        write(content)
        stored = uuid.uuid4().hex
        kept[stored] = (name, content.getvalue())
        self._target.tags[stored] = tuple(tags)
        return Stored(stored, len(content.getvalue()))

    @contextmanager
    def read(self, stored, name, timeout):
        if self._target.down:
            # As restic does: nothing comes, and it says why only when it ends.
            yield io.BytesIO(b"")
            self._reach()
        if self._kept.get(stored, (None,))[0] != name:
            raise Damaged(f"{name} is not in the repository")
        content = self._kept[stored][1]
        if self._target.spoil is not None and name.endswith(".tar"):
            content = self._target.spoil(content)
        if self._target.cut and name.endswith(".tar"):
            yield io.BytesIO(content[:len(content) // 2])
            raise EngineError("the target did not answer")
        stream = io.BytesIO(content)
        yield stream
        if stream.read(1):
            raise EngineError(f"{name} was not read to its end")

    def snapshots(self, timeout):
        self._reach("snapshots")
        return [Snapshot(stored, self._target.tags[stored]) for stored in self._kept]

    def forget(self, stored, timeout):
        self._reach("forget")
        for id_ in stored:
            self._kept.pop(id_, None)

    def prune(self, timeout):
        self._reach("prune")
        if self._place not in self._target.repositories:
            return 0
        self._target.pruned.append(self._name)
        return 0
