"""The index of a volume's archive, rewritten on its way into Incus (ADR 0020, "Restore")."""

import hashlib
import io
import pathlib
import signal
import tarfile
from contextlib import contextmanager

import pytest
import yaml

from domains.backups import archive, rewrite
from domains.backups.archive import BrokenArchive, Copied

RECORDED = (pathlib.Path(__file__).parent / "fixtures" / "index.yaml").read_bytes()
STACK = "11111111-1111-4111-8111-111111111111"
KEYS = {"user.corral.stack": STACK, "user.corral.revision": "7",
        "user.corral.restore": "r1", "user.corral.role": "data"}
IDMAP = ('[{"Isuid":true,"Isgid":false,"Hostid":1000000,"Nsid":0,"Maprange":1000000000},'
         '{"Isuid":false,"Isgid":true,"Hostid":1000000,"Nsid":0,"Maprange":1000000000}]')
BLOB = bytes(range(256)) * 40


class AsWritten(yaml.SafeLoader):
    """Timestamps stay text, as Incus reads them."""


AsWritten.yaml_implicit_resolvers = {
    first: [(tag, pattern) for tag, pattern in resolvers if not tag.endswith(":timestamp")]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()}


def loaded(text: bytes) -> dict:
    return yaml.load(text, Loader=AsWritten)        # noqa: S506 - a SafeLoader


def new_index(text: bytes = RECORDED, **changes) -> bytes:
    wanted = {"name": "corral-restore-r1-0", "keys": KEYS, "size": "2GiB", "idmap": IDMAP}
    return rewrite.index(text, **{**wanted, **changes})


def exported(index: bytes = RECORDED, fmt=tarfile.USTAR_FORMAT, pax: dict | None = None) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=fmt) as tar:
        entry = tarfile.TarInfo(rewrite.INDEX)
        entry.size = len(index)
        entry.pax_headers = pax or {}
        tar.addfile(entry, io.BytesIO(index))
        root = tarfile.TarInfo(archive.VOLUME)
        root.type = tarfile.DIRTYPE
        tar.addfile(root)
        for name, content in (("blob", BLOB), ("marker", b"first\n")):
            entry = tarfile.TarInfo(f"{archive.VOLUME}/{name}")
            entry.size = len(content)
            tar.addfile(entry, io.BytesIO(content))
    return out.getvalue()[:out.getvalue().rindex(b"first\n") + 512 + 1024]


def member_end(index: bytes) -> int:
    """Where the entry after the index starts: its header, then its content in whole blocks."""
    return 512 + -(-len(index) // 512) * 512


def recorded(data: bytes) -> Copied:
    return Copied(len(data), hashlib.sha256(data).hexdigest())


def chunked(data: bytes, size: int):
    return (data[at:at + size] for at in range(0, len(data), size))


def passed(data: bytes, size: int = 4096, expected: Copied | None = None, change=new_index):
    return b"".join(rewrite.stream(chunked(data, size), change, expected or recorded(data)))


def with_size(header: bytes, size: int) -> bytes:
    """The header with another size, in base 256, as GNU tar writes one octal cannot hold."""
    header = header[:124] + tarfile.itn(size, 12, tarfile.GNU_FORMAT) + header[136:]
    return header[:148] + b"%06o\0 " % tarfile.calc_chksums(header)[0] + header[156:]


@contextmanager
def at_most(seconds: int):
    def late(signum, frame):
        raise TimeoutError(f"still reading after {seconds} s")
    previous = signal.signal(signal.SIGALRM, late)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def members(data: bytes) -> dict:
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        return {m.name: tar.extractfile(m).read() if m.isreg() else None for m in tar}


# -- the index ------------------------------------------------------------------------------------

def test_the_volume_gets_the_new_name_the_new_keys_and_no_old_one():
    before, after = loaded(RECORDED), loaded(new_index())
    assert after["name"] == after["config"]["volume"]["name"] == "corral-restore-r1-0"
    assert after["config"]["volume"]["config"] == {**KEYS, "size": "2GiB",
                                                   "volatile.idmap.last": IDMAP}
    assert "user.corral.backup" in before["config"]["volume"]["config"]
    # Nothing else moved.
    for document in (before, after):
        document.pop("name")
        document["config"]["volume"].pop("name")
        document["config"]["volume"].pop("config")
    assert after == before


def test_what_it_does_not_own_leaves_as_it_came():
    text = new_index().decode()
    assert "    created_at: 2026-12-23T06:16:47.138610354Z\n" in text
    assert '    description: ""\n' in text and "    used_by: []\n" in text
    assert "optimized: false\n" in text
    # A number has to stay a string: Go reads a volume's config as text.
    assert "      user.corral.revision: '7'\n" in text
    assert rewrite.index(RECORDED, name="corral-backup-b268cc1c-0", size="1GiB", idmap=None, keys={
        "user.corral.backup": "b268cc1c-2fb9-470f-98ff-75214e29cd98",
        "user.corral.revision": "1",
        "user.corral.stack": "264d8fe6-ff66-4c12-a0a3-d7d2b552b4ce"}).splitlines()[:9] == \
        RECORDED.splitlines()[:9]


def test_a_volume_without_a_key_gets_its_keys_all_the_same():
    """An empty map arrives as `config: {}`, and the keys still go in."""
    start = RECORDED.index(b"    config:\n")
    end = RECORDED.index(b"    description:")
    bare = RECORDED[:start] + b"    config: {}\n" + RECORDED[end:]
    assert loaded(bare)["config"]["volume"]["config"] == {}
    assert loaded(new_index(bare, idmap=None))["config"]["volume"]["config"] == {
        **KEYS, "size": "2GiB"}


def test_an_id_map_in_the_index_is_replaced_by_the_one_recorded():
    stale = RECORDED.replace(b"      size: 1GiB\n",
                             b"      size: 1GiB\n      volatile.idmap.last: '[]'\n")
    assert loaded(new_index(stale))["config"]["volume"]["config"]["volatile.idmap.last"] == IDMAP
    assert "volatile.idmap.last" not in loaded(new_index(stale, idmap=None))[
        "config"]["volume"]["config"]


@pytest.mark.parametrize("extra", [
    b"snapshots:\n- s1\n",
    b"config:\n  volume_snapshots:\n  - name: s1\n    config: {user.corral.stack: x}\n",
])
def test_an_archive_with_snapshots_is_refused(extra):
    text = RECORDED + extra if extra.startswith(b"snapshots") else RECORDED.replace(
        b"config:\n", extra, 1)
    with pytest.raises(BrokenArchive, match="snapshots"):
        new_index(text)


@pytest.mark.parametrize("text", [b"name: [", b"name: x\n", b"config: {volume: {}}\n", b"- a\n"])
def test_an_index_that_is_not_one_is_refused(text):
    with pytest.raises(BrokenArchive):
        new_index(text)


SIZE = b"      size: 1GiB\n"


@pytest.mark.parametrize("extra", [
    b"      ? {a: b}\n      : c\n",
    # A merge key: Go's YAML applies it, so the volume would get keys that are in no name here.
    b"      <<: {user.corral.volume: data, user.corral.backup: b1}\n",
    b"      1: one\n"], ids=["a mapping", "a merge key", "a number"])
def test_a_volume_key_that_is_not_a_name_is_refused(extra):
    with pytest.raises(BrokenArchive, match="not a name"):
        new_index(RECORDED.replace(SIZE, SIZE + extra))


@pytest.mark.parametrize("text", [
    RECORDED + b"config:\n  volume:\n    name: x\n    config: {user.corral.volume: data}\n",
    RECORDED.replace(SIZE, SIZE + b"      size: 2GiB\n"),
    RECORDED.replace(b"    config:\n", b"    config: {user.corral.volume: data}\n    config:\n", 1),
], ids=["the index", "the volume's config", "the volume"])
def test_a_key_written_twice_is_refused(text):
    """One reader takes the first and another the last, so only one of them would be rewritten."""
    with pytest.raises(BrokenArchive, match="twice"):
        new_index(text)


# -- the archive ----------------------------------------------------------------------------------

@pytest.mark.parametrize("size", [1, 7, 511, 512, 513, 1024, 4096, 1 << 20])
def test_only_the_index_changes_whatever_the_chunks(size):
    data = exported()
    out = passed(data, size)
    assert members(out) == {**members(data), rewrite.INDEX: new_index()}
    # Everything after the index is the same bytes, and the archive is whole.
    assert out[member_end(new_index()):] == data[member_end(RECORDED):]
    assert out[:512] != data[:512] and out[:124] == data[:124]
    assert archive.copy(chunked(out, 4096)).bytes == len(out)


@pytest.mark.parametrize("change, blocks", [
    (lambda text: new_index(text, idmap=None, keys={"user.corral.stack": STACK}), -1),
    (new_index, 0),
    (lambda text: new_index(text, keys={**KEYS, "user.corral.role": "r" * 3000}), 6),
])
def test_an_index_of_another_length_moves_the_rest_by_whole_blocks(change, blocks):
    data = exported()
    out = passed(data, change=change)
    assert len(out) - len(data) == blocks * 512
    assert member_end(change(RECORDED)) - member_end(RECORDED) == blocks * 512
    assert members(out)[f"{archive.VOLUME}/blob"] == BLOB
    assert members(out)[rewrite.INDEX] == change(RECORDED)


def test_what_differs_from_what_was_stored_never_gets_its_end():
    data = bytearray(exported())
    whole = recorded(bytes(data))
    data[len(data) // 2] ^= 1
    emitted = []
    with pytest.raises(BrokenArchive, match="not what was stored"):
        for piece in rewrite.stream(chunked(bytes(data), 4096), new_index, whole):
            emitted.append(piece)
    with pytest.raises(BrokenArchive):
        archive.copy(iter(emitted))


@pytest.mark.parametrize("cut", ["a file boundary", "inside a file", "its end blocks"])
def test_an_archive_that_stops_early_never_gets_its_end(cut):
    data = exported()
    short = {"a file boundary": data[:data.index(b"backup/volume/marker")],
             "inside a file": data[:3000], "its end blocks": data[:-1024]}[cut]
    emitted = []
    with pytest.raises(BrokenArchive):
        for piece in rewrite.stream(chunked(short, 512), new_index, recorded(data)):
            emitted.append(piece)
    # Whatever went out is 1024 bytes short of anything Incus could take for the archive.
    assert len(b"".join(emitted)) <= len(short) + 512 - 1024
    # Recorded as it is, a short archive still has no end to give.
    with pytest.raises(BrokenArchive, match="without its end"):
        passed(short)


def test_an_archive_that_does_not_start_with_the_index_is_refused():
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        entry = tarfile.TarInfo("backup/other")
        entry.size = 3
        tar.addfile(entry, io.BytesIO(b"abc"))
    for data in (out.getvalue(), b"\x00" * 4096, b"not a tar at all" * 100, b""):
        with pytest.raises(BrokenArchive):
            passed(data)


def test_another_file_first_is_not_taken_for_the_index():
    """It reads as an index, and the real one follows it: Incus would read the second."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name in ("backup/other.yaml", rewrite.INDEX):
            entry = tarfile.TarInfo(name)
            entry.size = len(RECORDED)
            tar.addfile(entry, io.BytesIO(RECORDED))
    with pytest.raises(BrokenArchive, match="first entry is not a plain"):
        passed(out.getvalue())


def test_an_index_that_is_a_link_is_refused():
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        entry = tarfile.TarInfo(rewrite.INDEX)
        entry.type, entry.linkname = tarfile.SYMTYPE, "volume/index.yaml"
        tar.addfile(entry)
    with pytest.raises(BrokenArchive, match="first entry is not a plain"):
        passed(out.getvalue())


@pytest.mark.parametrize("pax", [{"comment": "from another tar"}, {"size": str(len(RECORDED))}],
                         ids=["a comment", "the size"])
def test_an_index_behind_a_pax_header_is_refused(pax):
    """Incus writes none, and what a pax record says of the entry after it is read one way by
    Python and another by Go, which Incus reads the index with."""
    data = exported(fmt=tarfile.PAX_FORMAT, pax=pax)
    assert data[156:157] == b"x" and members(data)[rewrite.INDEX] == RECORDED
    with pytest.raises(BrokenArchive, match="first entry is not a plain"):
        passed(data)


def raw(name: bytes, content: bytes, *, kind=b"0", magic=tarfile.POSIX_MAGIC, prefix=b"",
        size: bytes | None = None) -> bytes:
    """One entry, written field by field: the forms tarfile itself does not write."""
    header = bytearray(512)
    header[:len(name)] = name
    header[100:124] = b"0000644\0" + b"0000000\0" * 2
    header[124:136] = size or b"%011o\0" % len(content)
    header[136:148] = b"00000000000\0"
    header[156:157] = kind
    header[257:257 + len(magic)] = magic
    header[345:345 + len(prefix)] = prefix
    header[148:156] = b"%06o\0 " % tarfile.calc_chksums(bytes(header))[0]
    return bytes(header) + content + bytes(-len(content) % 512)


def record(key: bytes, value: bytes) -> bytes:
    """A pax record, whose length counts its own digits."""
    rest = b" " + key + b"=" + value + b"\n"
    length = len(rest) + 1
    while len(str(length)) + len(rest) != length:
        length = len(str(length)) + len(rest)
    return str(length).encode() + rest


THEIRS = RECORDED.replace(b"264d8fe6-ff66-4c12-a0a3-d7d2b552b4ce", b"another-stack")
REST = raw(archive.VOLUME.encode(), b"", kind=b"5") + bytes(1024)


@pytest.mark.parametrize("start", [
    # Python gives the entry after it the name in the record; Go keeps `decoy`.
    raw(b"PaxHeader", record(b"GNU.sparse.name", rewrite.INDEX.encode()), kind=b"x")
    + raw(b"decoy", RECORDED),
    # Without the magic Python still joins the prefix to the name; Go reads `index.yaml`.
    raw(b"index.yaml", RECORDED, magic=b"", prefix=b"backup"),
], ids=["a name in a pax record", "a prefix and no magic"])
def test_an_entry_that_only_python_reads_as_the_index_is_not_rewritten(start):
    """Incus would take the keys of the index after it, another stack's, as they came."""
    assert b"another-stack" in THEIRS
    data = start + raw(rewrite.INDEX.encode(), THEIRS) + REST
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        assert tar.next().name == rewrite.INDEX         # what tarfile takes the first one for
    with pytest.raises(BrokenArchive, match="first entry is not a plain"):
        passed(data)


@pytest.mark.parametrize("changes", [
    {"kind": b"7"}, {"kind": b"S"}, {"kind": b"\0"}, {"magic": tarfile.GNU_MAGIC}, {"magic": b""},
    {"prefix": b"x"}, {"name": rewrite.INDEX.encode() + b"\0x"},
    {"size": b"\x80" + bytes(10) + b"\x05"}, {"size": b"\xff" * 11 + b"\x00"},
    {"size": b"       1500 "}], ids=repr)
def test_an_index_header_in_any_form_incus_does_not_write_is_refused(changes):
    """Among them a size in base 256, which may be negative: the next header would then be
    looked for at the same place for ever."""
    changes = dict(changes)
    data = raw(changes.pop("name", rewrite.INDEX.encode()), RECORDED, **changes) + REST
    with at_most(5), pytest.raises(BrokenArchive, match="first entry is not a plain"):
        passed(data)
    whole = raw(rewrite.INDEX.encode(), RECORDED) + REST
    assert members(passed(whole))[rewrite.INDEX] == new_index()


def test_an_index_header_with_another_checksum_is_refused():
    data = bytearray(raw(rewrite.INDEX.encode(), RECORDED) + REST)
    data[150] ^= 1
    with pytest.raises(BrokenArchive, match="first entry is not a plain"):
        passed(bytes(data))


def test_an_index_is_looked_for_only_at_the_start():
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        entry = tarfile.TarInfo(rewrite.INDEX)
        entry.size = 5 << 20
        tar.addfile(entry, io.BytesIO(bytes(5 << 20)))
    read = []

    def counted():
        for chunk in chunked(out.getvalue(), 1 << 20):
            read.append(len(chunk))
            yield chunk
    with pytest.raises(BrokenArchive):
        b"".join(rewrite.stream(counted(), new_index, recorded(out.getvalue())))
    assert sum(read) <= 5 << 20
