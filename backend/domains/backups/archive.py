"""
Passing on the tar Incus exports, and knowing that it was whole (ADR 0020).

Incus answers 200 before it reads the volume, and once sent an archive that stopped after its
index (a btrfs snapshot exported directly, lab, 2026-12-23). A tar says where it ends, with two
blocks of zeros, and nothing before that point is proof.
"""

import hashlib
import tarfile
from collections.abc import Iterable
from dataclasses import dataclass
from typing import BinaryIO

_END = bytes(2 * tarfile.BLOCKSIZE)
VOLUME = "backup/volume"            # the volume's root in the archive


class BrokenArchive(Exception):
    """The archive ended early, or is not an export of a volume."""


@dataclass(frozen=True)
class Copied:
    bytes: int
    sha256: str


class _Tee:
    """What tarfile reads, passed on to the sink as it goes by."""

    def __init__(self, chunks: Iterable[bytes], sink: BinaryIO | None):
        self._chunks, self._sink = iter(chunks), sink
        self._buffer = b""
        self._digest = hashlib.sha256()
        self.total = 0
        self.tail = b""

    def _next(self) -> bytes:
        chunk = next(self._chunks, b"")
        if chunk:
            self._digest.update(chunk)
            self.total += len(chunk)
            self.tail = (self.tail + chunk)[-len(_END):]
            if self._sink is not None:
                self._sink.write(chunk)
        return chunk

    def read(self, size: int) -> bytes:
        parts, have = [self._buffer], len(self._buffer)
        while have < size:
            chunk = self._next()
            if not chunk:
                break
            parts.append(chunk)
            have += len(chunk)
        data = b"".join(parts)
        self._buffer = data[size:]
        return data[:size]

    def drain(self) -> None:
        while self._next():
            pass

    def hexdigest(self) -> str:
        return self._digest.hexdigest()


def copy(chunks: Iterable[bytes], sink: BinaryIO | None = None) -> Copied:
    """Pass every byte to `sink` and return their count and hash. Raises BrokenArchive when the
    archive has no end, and then the sink holds a part of it that must not be kept."""
    tee = _Tee(chunks, sink)
    found = False
    try:
        with tarfile.open(fileobj=tee, mode="r|", bufsize=1 << 20) as tar:
            for member in tar:
                found = found or member.name == VOLUME
                tar.members = []            # it would keep every entry of a large volume
            end = tar.offset                # where it stopped: the end blocks, or the cut
    except tarfile.TarError as error:
        raise BrokenArchive(f"the archive is cut or damaged ({error})") from None
    tee.drain()
    if tee.total < end + len(_END) or tee.tail != _END:
        raise BrokenArchive(f"the archive stops at {tee.total} bytes without its end")
    if not found:
        raise BrokenArchive(f"the archive has no {VOLUME}")
    return Copied(tee.total, tee.hexdigest())
