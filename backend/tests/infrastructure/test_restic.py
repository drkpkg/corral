"""The backup engine with the real restic, over a real S3 and a real FTP server (ADR 0020)."""

import hashlib
import os

import pytest

from domains.backups.port import EngineError, TargetError
from infrastructure import restic, restic_server
from infrastructure.restic import Restic
from infrastructure.targets import open_target
from tests.infrastructure.targets import servers

DATA = os.urandom(20 << 20)     # restic cuts chunks of up to 8 MiB: the last one is under half


class Memory:
    """A target that can be broken on purpose."""

    def __init__(self):
        self.files, self.down, self.closed = {}, False, False

    def _up(self):
        if self.down:
            raise TargetError("the disk is full")

    def put(self, path, data):
        self._up()
        self.files[path] = data

    def get(self, path, start=0, length=None):
        from domains.backups.port import MissingFile
        self._up()
        if path not in self.files:
            raise MissingFile(path)
        return self.files[path][start:None if length is None else start + length]

    def size(self, path):
        return len(self.get(path))

    def list(self, directory):
        from domains.backups.port import Entry
        self._up()
        return [Entry(p, len(d)) for p, d in self.files.items() if p.startswith(directory + "/")]

    def delete(self, path):
        self._up()
        self.files.pop(path, None)

    def close(self):
        self.closed = True


def write(data):
    return lambda sink: sink.write(data)


def read(engine, stored, name="v.tar"):
    with engine.read(stored.id, name, 60) as stream:
        return stream.read()


@pytest.mark.parametrize("kind", ["s3", "ftp"])
@pytest.mark.parametrize("password", ["a-recovery-key", None])
def test_it_stores_and_reads_back_over_a_real_server(kind, password, tmp_path):
    server = None
    if kind == "s3":
        settings = servers.bucket()
    else:
        server = servers.Ftp(tmp_path)
        settings = server.settings()
    try:
        with Restic(open_target(kind, settings, "nas/shop"), password) as engine:
            first = engine.store("v.tar", ["b1"], write(DATA), 120)
            again = engine.store("v.tar", ["b2"], write(DATA + b"more"), 120)
            assert first.added > len(DATA) * 0.9 and again.added < len(DATA) // 2
            assert read(engine, first) == DATA and read(engine, again) == DATA + b"more"
    finally:
        if server:
            server.stop()


def test_an_input_that_breaks_leaves_no_snapshot_and_its_error_goes_on():
    target = Memory()
    engine = Restic(target, "key")

    def broken(sink):
        sink.write(DATA)
        raise ValueError("the archive is cut")
    with pytest.raises(ValueError, match="cut"):
        engine.store("v.tar", [], broken, 60)
    assert not [p for p in target.files if p.startswith("snapshots/")]
    assert read(engine, engine.store("v.tar", [], write(DATA), 60)) == DATA   # its lock is gone


def test_a_damaged_or_missing_chunk_is_found_on_reading():
    target = Memory()
    engine = Restic(target, "key")
    stored = engine.store("v.tar", [], write(DATA), 60)
    pack = max((p for p in target.files if p.startswith("data/")),
               key=lambda p: len(target.files[p]))
    whole = target.files[pack]
    target.files[pack] = whole[:5000] + bytes([whole[5000] ^ 1]) + whole[5001:]
    with pytest.raises(EngineError):
        read(engine, stored)


def test_reading_part_of_it_proves_nothing():
    engine = Restic(Memory(), "key")
    stored = engine.store("v.tar", [], write(DATA), 60)
    with pytest.raises(EngineError, match="not read to its end"):
        with engine.read(stored.id, "v.tar", 60) as stream:
            stream.read(10)


def test_a_wrong_password_is_refused_and_is_not_a_new_repository():
    target = Memory()
    Restic(target, "key").store("v.tar", [], write(b"x"), 60)
    before = dict(target.files)
    with pytest.raises(EngineError, match="could not be opened"):
        Restic(target, "other").store("v.tar", [], write(b"x"), 60)
    assert target.files == before


def test_a_target_that_stops_answering_ends_the_command_with_its_reason(monkeypatch):
    monkeypatch.setattr(restic_server, "GIVE_UP_AFTER", 2)
    target = Memory()
    target.down = True
    with pytest.raises(EngineError, match="the disk is full"):
        Restic(target, "key").store("v.tar", [], write(DATA), 60)


def test_it_ends_at_its_time_limit():
    import time
    engine = Restic(Memory(), "key")

    def slow(sink):
        for _ in range(100):
            time.sleep(0.05)
            sink.write(os.urandom(1 << 17))
    with pytest.raises(EngineError, match="time limit"):
        engine.store("v.tar", [], slow, 0.5)


def test_the_password_and_corrals_own_keys_stay_out_of_reach(monkeypatch):
    """argv is readable by every user of the host, and restic has no use for corral's keys."""
    monkeypatch.setenv("CORRAL_ENCRYPTION_KEY", "corrals-own-key")
    seen = []
    popen = restic.subprocess.Popen
    monkeypatch.setattr(restic.subprocess, "Popen", lambda command, **more: (
        seen.append((command, more["env"])), popen(command, **more))[1])
    target = Memory()
    with Restic(target, "the-recovery-key") as engine:
        engine.store("v.tar", [], write(DATA), 60)
    assert seen and target.closed
    for command, environment in seen:
        assert "the-recovery-key" not in " ".join(command)
        assert "corrals-own-key" not in str(environment)
    assert hashlib.sha256(DATA).hexdigest() not in target.files
