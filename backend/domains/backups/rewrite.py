"""
Giving a volume's archive a new name and new keys while it passes from the backup to Incus
(ADR 0020, "Restore"), and knowing that all of it passed.

Measured on Incus 7.8 (lab/README.md, "Volume import for a restore"):

* An imported volume gets its name from the top of `backup/index.yaml` and its whole config from
  `config.volume.config`, `volatile.*` keys included. No header and no other field decides either.
* `created_at` has to stay as Incus wrote it. Loaded and dumped by PyYAML it comes back with a
  space and an offset, and Incus answers 400. So the index is edited as YAML nodes, and every
  scalar that is not replaced leaves as it came.
* The files in the archive are owned as the source volume's id map left them. A volume imported
  without that map in `volatile.idmap.last` is shifted once more when a container mounts it, and
  every file then belongs to the wrong user.
* An archive that stops between two files is imported as if it were whole. Only the end of the
  HTTP request tells Incus that it has everything, so `stream` gives the last bytes only when the
  bytes it was given are the ones the backup recorded.
* An export starts with the index's own header: ustar, a regular file, its whole name in the name
  field and its size in octal. Nothing else is taken for it.
"""

import hashlib
import re
import tarfile
from collections.abc import Callable, Iterable, Iterator

import yaml

from domains.backups.archive import BrokenArchive, Copied
from infrastructure.incus.ownership import PREFIX

INDEX = "backup/index.yaml"
IDMAP = "volatile.idmap.last"
_BLOCK = tarfile.BLOCKSIZE
_END = bytes(2 * _BLOCK)
_SEARCH = 4 << 20               # the index is the first member, well inside this
_STRING = "tag:yaml.org,2002:str"
_OCTAL = re.compile(rb"[0-7]{11}\0")


# -- the index ------------------------------------------------------------------------------------

class NotRewritable(BrokenArchive):
    """The archive's index has a form corral does not rewrite. It may be just what was stored."""


def _entry(mapping: yaml.MappingNode, key: str) -> yaml.Node | None:
    for name, value in mapping.value:
        if name.value == key:
            return value
    return None


def _mapping(parent: yaml.Node | None, key: str) -> yaml.MappingNode:
    """The section `key` of `parent`, read the one way every YAML reader reads it: each of its
    keys is a plain name and is there once. A merge key (`<<`) brings in keys that are in no
    name here, and of a key written twice one reader takes the first and another the last."""
    found = _entry(parent, key) if isinstance(parent, yaml.MappingNode) else None
    if not isinstance(found, yaml.MappingNode):
        raise NotRewritable(f"the archive's index has no `{key}` section")
    _plain(found, key)
    return found


def _plain(mapping: yaml.MappingNode, where: str) -> None:
    names = [name.value for name, _ in mapping.value
             if isinstance(name, yaml.ScalarNode) and name.tag == _STRING]
    if len(names) != len(mapping.value):
        raise NotRewritable(f"the archive's index has a key in `{where}` that is not a name")
    if len(set(names)) != len(names):
        raise NotRewritable(f"the archive's index has a key twice in `{where}`")


def _put(mapping: yaml.MappingNode, key: str, value: str) -> None:
    """Set a string, where the key already is or at the end. The emitter quotes what would read
    as a number or a boolean."""
    node = yaml.ScalarNode(_STRING, value)
    for position, (name, _) in enumerate(mapping.value):
        if name.value == key:
            mapping.value[position] = (name, node)
            return
    mapping.value.append((yaml.ScalarNode(_STRING, key), node))


def _listed(node: yaml.Node | None) -> bool:
    return isinstance(node, yaml.CollectionNode) and bool(node.value)


def index(text: bytes, *, name: str, keys: dict[str, str], size: str,
          idmap: str | None) -> bytes:
    """`backup/index.yaml` for a volume called `name` that carries `keys` and no other
    `user.corral.*` key, with this `size` and this id map (None: its files were never shifted).
    """
    try:
        root = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError:
        raise NotRewritable("the archive's index is not YAML") from None
    if not isinstance(root, yaml.MappingNode):
        raise NotRewritable("the archive's index is not a mapping")
    _plain(root, "the index")
    described = _mapping(root, "config")
    volume = _mapping(described, "volume")
    config = _mapping(volume, "config")
    if _listed(_entry(root, "snapshots")) or _listed(_entry(described, "volume_snapshots")):
        raise NotRewritable("the archive holds snapshots, and each carries keys of its own")
    _put(root, "name", name)
    _put(volume, "name", name)
    config.value = [(key, value) for key, value in config.value
                    if not key.value.startswith(PREFIX) and key.value != IDMAP]
    config.flow_style = False       # a volume without a key has `config: {}`
    _put(config, "size", size)
    for key in sorted(keys):
        _put(config, key, keys[key])
    if idmap is not None:
        _put(config, IDMAP, idmap)
    return yaml.serialize(root, Dumper=yaml.SafeDumper, width=1 << 20,
                          allow_unicode=True).encode()


# -- the archive ----------------------------------------------------------------------------------

def _resized(header: bytes, size: int) -> bytes:
    """The header as it came, with another size and the checksum that goes with it."""
    fields = bytearray(header)
    fields[124:136] = f"{size:011o}\0".encode()
    fields[148:156] = b" " * 8
    fields[148:156] = f"{sum(fields):06o}\0 ".encode()
    return bytes(fields)


class _Input:
    """The archive as it arrives: counted and hashed, with its start kept for a look."""

    def __init__(self, chunks: Iterable[bytes]):
        self._chunks = iter(chunks)
        self._digest = hashlib.sha256()
        self.total = 0
        self.start = bytearray()

    def next(self) -> bytes:
        chunk = next(self._chunks, b"")
        self._digest.update(chunk)
        self.total += len(chunk)
        return chunk

    def need(self, size: int) -> None:
        while len(self.start) < size:
            chunk = self.next() if size <= _SEARCH else b""
            if not chunk:
                raise BrokenArchive(f"the archive does not start with a whole {INDEX}")
            self.start += chunk

    def read(self) -> Copied:
        return Copied(self.total, self._digest.hexdigest())


def _summed(header: bytes) -> bool:
    try:
        return tarfile.nti(header[148:156]) in tarfile.calc_chksums(header)
    except tarfile.HeaderError:
        return False


def _first_member(source: _Input) -> tuple[int, int]:
    """(the index's size, where the member after it starts), with the archive read that far.

    The first block has to be the index's own header, in the one form Incus writes it. A pax or
    long-name header before it, a name split with the prefix field, a header without the ustar
    magic or a size in base 256 is read one way by Python's tarfile and another by Go's
    archive/tar, which Incus reads the index with. The entry rewritten here would then not be
    the one Incus takes its keys from."""
    source.need(_BLOCK)
    header = bytes(source.start[:_BLOCK])
    name, _, after = header[:100].partition(b"\0")
    plain = (name == INDEX.encode() and not any(after) and header[156:157] == tarfile.REGTYPE
             and header[257:265] == tarfile.POSIX_MAGIC and not any(header[345:])
             and _OCTAL.fullmatch(header[124:136]) is not None and _summed(header))
    if not plain:
        raise NotRewritable(f"the archive's first entry is not a plain {INDEX}")
    size = int(header[124:135], 8)
    end = _BLOCK + -(-size // _BLOCK) * _BLOCK
    source.need(end)
    return size, end


def stream(chunks: Iterable[bytes], change: Callable[[bytes], bytes],
           expected: Copied) -> Iterator[bytes]:
    """The archive with its index replaced by `change(index)`, and every other byte as it came.

    The last two blocks, the archive's end, are given only if what was read is `expected`:
    the count and the hash recorded when the volume was stored. Otherwise this raises
    BrokenArchive with the end still held back, so whoever sends it never ends the request.
    """
    source = _Input(chunks)
    size, end = _first_member(source)
    content = change(bytes(source.start[_BLOCK:_BLOCK + size]))
    rewritten = (_resized(bytes(source.start[:_BLOCK]), len(content))
                 + content + bytes(-len(content) % _BLOCK))
    held = b""
    pieces = iter((rewritten, bytes(source.start[end:])))
    while True:
        piece = next(pieces, None) or source.next()
        if not piece:
            break
        held += piece
        if len(held) > len(_END):
            yield held[:-len(_END)]
            held = held[-len(_END):]
    if source.read() != expected:
        raise BrokenArchive(f"what the backup gave ({source.total} bytes) is not what was stored "
                            f"({expected.bytes} bytes, or another content)")
    if held != _END:
        raise BrokenArchive(f"the archive stops at {source.total} bytes without its end")
    yield held
