"""An export of a volume is whole, or it is refused (ADR 0020)."""

import hashlib
import io
import tarfile

import pytest

from domains.backups.archive import BrokenArchive, copy


def archive(files=(("backup/volume/data", b"x" * 70000),), root="backup/volume") -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        def add(name, data=None):
            info = tarfile.TarInfo(name)
            if data is None:
                info.type = tarfile.DIRTYPE
            else:
                info.size = len(data)
            tar.addfile(info, io.BytesIO(data or b""))
        add("backup/index.yaml", b"name: v\n")
        if root:
            add(root)
        for name, data in files:
            add(name, data)
    return out.getvalue()


def chunks(data, size=1000):
    return (data[i:i + size] for i in range(0, len(data), size))


@pytest.mark.parametrize("size", [1, 511, 1000, 1 << 20])
def test_every_byte_is_passed_on_and_hashed(size):
    data, sink = archive((("backup/volume/a", b"abc"),)), io.BytesIO()
    copied = copy(chunks(data, size), sink)
    assert sink.getvalue() == data
    assert (copied.bytes, copied.sha256) == (len(data), hashlib.sha256(data).hexdigest())


def test_an_empty_volume_is_whole():
    assert copy(chunks(archive(files=()))).bytes


def test_a_cut_at_any_block_is_refused():
    data = archive()
    end = len(data.rstrip(b"\0")) // 512 * 512 + 512        # where the content ends
    for cut in [0, 100, *range(512, end + 513, 512), end + 700]:
        with pytest.raises(BrokenArchive):
            copy(chunks(data[:cut]))
    assert copy(chunks(data[:end + 1024]))                  # two blocks of zeros: the end


def test_a_cut_after_a_file_that_ends_in_zeros_is_refused():
    data = archive((("backup/volume/zeros", bytes(4096)), ("backup/volume/b", b"b" * 600)))
    start = data.index(b"backup/volume/b")
    with pytest.raises(BrokenArchive):
        copy(chunks(data[:start]))


def test_an_archive_without_the_volume_is_refused():
    with pytest.raises(BrokenArchive, match="backup/volume"):
        copy(chunks(archive(files=(), root=None)))
