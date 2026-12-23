"""The backup engine with the real restic, over a real S3 and a real FTP server (ADR 0020)."""

import hashlib
import os
import sys
import threading
import time

import pytest

from domains.backups.port import Damaged, EngineError, NoRepository, TargetError
from infrastructure import restic, restic_server
from infrastructure.restic import Restic
from infrastructure.targets import open_target
from tests.infrastructure.targets import servers

DATA = os.urandom(20 << 20)     # restic cuts chunks of up to 8 MiB: the last one is under half


class Memory:
    """A target that can be broken on purpose. `on_lock` is called once, when a restic has
    locked the repository and before it is told so."""

    def __init__(self):
        self.files, self.down, self.closed = {}, False, False
        self.on_lock = None

    def _up(self):
        if self.down:
            raise TargetError("the disk is full")

    def put(self, path, data):
        self._up()
        self.files[path] = data
        if path.startswith("locks/") and self.on_lock is not None:
            called, self.on_lock = self.on_lock, None
            called()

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
        return [Entry(p, len(d)) for p, d in list(self.files.items())
                if p.startswith(directory + "/")]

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
            first = engine.store("v.tar", ["b1"], write(DATA), 120, new=True)
            again = engine.store("v.tar", ["b2"], write(DATA + b"more"), 120, new=True)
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
        engine.store("v.tar", [], broken, 60, new=True)
    assert not [p for p in target.files if p.startswith("snapshots/")]
    again = engine.store("v.tar", [], write(DATA), 60, new=True)
    assert read(engine, again) == DATA          # its lock is gone


def test_a_damaged_or_missing_chunk_is_found_on_reading():
    target = Memory()
    engine = Restic(target, "key")
    stored = engine.store("v.tar", [], write(DATA), 60, new=True)
    pack = max((p for p in target.files if p.startswith("data/")),
               key=lambda p: len(target.files[p]))
    whole = target.files[pack]
    target.files[pack] = whole[:5000] + bytes([whole[5000] ^ 1]) + whole[5001:]
    with pytest.raises(Damaged):
        read(engine, stored)
    del target.files[pack]
    with pytest.raises(Damaged):
        read(engine, stored)
    target.files[pack] = whole
    assert read(engine, stored) == DATA
    engine.forget([stored.id], 60)
    with pytest.raises(Damaged):
        read(engine, stored)


def _down(target, monkeypatch):
    target.down = True


def _stops_midway(target, monkeypatch):
    """Its first packs are read, and nothing after them."""
    whole, left = target.get, [2]

    def get(path, *args):
        if path.startswith("data/"):
            left[0] -= 1
            if left[0] < 0:
                raise TargetError("the disk is full")
        return whole(path, *args)
    monkeypatch.setattr(target, "get", get)


def _no_repository(target, monkeypatch):
    target.files.clear()


def _another_key(target, monkeypatch):
    target.files = {path: data for path, data in target.files.items()
                    if not path.startswith("keys/")}


@pytest.mark.parametrize("happens, limit, why", [
    (_down, 60, "the disk is full"), (_stops_midway, 60, "the disk is full"),
    (_no_repository, 60, "no repository"), (_another_key, 60, "."),
    (lambda *_: None, 0.001, "time limit")])
def test_what_could_not_be_read_is_not_told_as_damage(happens, limit, why, monkeypatch):
    monkeypatch.setattr(restic_server, "GIVE_UP_AFTER", 2)
    target = Memory()
    stored = Restic(target, "key").store("v.tar", [], write(DATA), 60, new=True)
    happens(target, monkeypatch)
    with pytest.raises(EngineError, match=why) as error:
        with Restic(target, "key").read(stored.id, "v.tar", limit) as stream:
            while stream.read(1 << 20):
                pass
    assert not isinstance(error.value, Damaged)


# restic, once it has asked for one file for its 15 minutes: it ends as it does for damage.
GAVE_UP = """#!{python}
import http.client, os, socket, sys
link = http.client.HTTPConnection("restic")
link.sock = socket.socket(socket.AF_UNIX)
link.sock.connect(os.environ["RESTIC_REPOSITORY"].removeprefix("rest:http+unix://")[:-2])
link.request("GET", "/config")
sys.exit(1 if link.getresponse().status == 500 else 3)
"""


def test_a_file_the_target_does_not_give_is_not_told_as_damage(monkeypatch, tmp_path):
    program = tmp_path / "restic"
    program.write_text(GAVE_UP.format(python=sys.executable))
    program.chmod(0o755)
    monkeypatch.setattr(restic, "_binary", lambda: str(program))
    target = Memory()
    target.down = True
    with pytest.raises(EngineError, match="the disk is full") as error:
        with Restic(target, "key").read("0" * 64, "v.tar", 60) as stream:
            stream.read()
    assert not isinstance(error.value, Damaged)


def test_reading_part_of_it_proves_nothing():
    engine = Restic(Memory(), "key")
    stored = engine.store("v.tar", [], write(DATA), 60, new=True)
    with pytest.raises(EngineError, match="not read to its end"):
        with engine.read(stored.id, "v.tar", 60) as stream:
            stream.read(10)


def test_a_wrong_password_is_refused_and_is_not_a_new_repository():
    target = Memory()
    Restic(target, "key").store("v.tar", [], write(b"x"), 60, new=True)
    before = dict(target.files)
    with pytest.raises(EngineError, match="could not be opened"):
        Restic(target, "other").store("v.tar", [], write(b"x"), 60, new=True)
    assert target.files == before


def test_a_target_that_stops_answering_ends_the_command_with_its_reason(monkeypatch):
    monkeypatch.setattr(restic_server, "GIVE_UP_AFTER", 2)
    target = Memory()
    target.down = True
    with pytest.raises(EngineError, match="the disk is full"):
        Restic(target, "key").store("v.tar", [], write(DATA), 60, new=True)


def test_it_ends_at_its_time_limit():
    engine = Restic(Memory(), "key")

    def slow(sink):
        for _ in range(100):
            time.sleep(0.05)
            sink.write(os.urandom(1 << 17))
    with pytest.raises(EngineError, match="time limit"):
        engine.store("v.tar", [], slow, 0.5, new=True)


def test_the_password_and_corrals_own_keys_stay_out_of_reach(monkeypatch):
    """argv is readable by every user of the host, and restic has no use for corral's keys."""
    monkeypatch.setenv("CORRAL_ENCRYPTION_KEY", "corrals-own-key")
    seen = []
    popen = restic.subprocess.Popen
    monkeypatch.setattr(restic.subprocess, "Popen", lambda command, **more: (
        seen.append((command, more["env"])), popen(command, **more))[1])
    target = Memory()
    with Restic(target, "the-recovery-key") as engine:
        engine.store("v.tar", [], write(DATA), 60, new=True)
    assert seen and target.closed
    for command, environment in seen:
        assert "the-recovery-key" not in " ".join(command)
        assert "corrals-own-key" not in str(environment)
    assert hashlib.sha256(DATA).hexdigest() not in target.files


# -- letting go -----------------------------------------------------------------------------------

def kept(target, directory="data"):
    return sum(len(d) for p, d in target.files.items() if p.startswith(f"{directory}/"))


def names(engine):
    return {s.id: s.tags for s in engine.snapshots(60)}


def test_what_was_forgotten_already_does_not_keep_the_rest():
    target = Memory()
    engine = Restic(target, "key")
    first, second, third = (engine.store("v.tar", [tag, "volume=v"], write(tag.encode()), 60,
                                         new=True) for tag in ("b1", "b2", "b3"))
    assert names(engine) == {first.id: ("b1", "volume=v"), second.id: ("b2", "volume=v"),
                             third.id: ("b3", "volume=v")}
    engine.forget([first.id], 60)
    engine.forget([first.id, second.id, "0" * 64], 60)
    assert set(names(engine)) == {third.id} and read(engine, third) == b"b3"
    engine.forget([first.id], 60)


def test_a_prune_frees_what_was_forgotten_and_what_a_cut_upload_left():
    target = Memory()
    engine = Restic(target, "key")
    stays = engine.store("v.tar", ["b1"], write(b"small"), 60, new=True)
    small = kept(target)
    engine.forget([engine.store("v.tar", ["b2"], write(DATA), 60, new=True).id], 60)

    whole = kept(target)

    def cut(sink):
        # restic sends while it reads. Without the wait, how much had been sent is luck.
        sink.write(os.urandom(40 << 20))
        deadline = time.monotonic() + 30
        while kept(target) < whole + (16 << 20) and time.monotonic() < deadline:
            time.sleep(0.01)
        raise ValueError("cut")
    with pytest.raises(ValueError):
        engine.store("v.tar", ["b3"], cut, 60, new=True)
    before = kept(target)
    assert before > len(DATA) + (16 << 20)
    freed = engine.prune(60)
    assert kept(target) < small + 5000 and freed > len(DATA) + (16 << 20)
    assert read(engine, stays) == b"small"
    assert engine.prune(60) == 0


def _killed_prune(target):
    """A prune that was killed once it had the repository to itself."""
    engine = Restic(target, "key")
    held = threading.Event()
    target.on_lock = held.set
    process = engine._start(["prune"], 60)
    assert held.wait(30)
    process.kill()
    process.finish()
    assert kept(target, "locks")


@pytest.mark.parametrize("after", [
    lambda engine: engine.store("v.tar", [], write(b"y"), 60, new=True),
    lambda engine: engine.prune(60),
    lambda engine: engine.forget(list(names(engine)), 60)], ids=["store", "prune", "forget"])
def test_the_lock_of_a_prune_that_was_killed_stops_nothing(after):
    target = Memory()
    Restic(target, "key").store("v.tar", [], write(b"x"), 60, new=True)
    _killed_prune(target)
    after(Restic(target, "key"))
    assert not kept(target, "locks")


def test_a_backup_can_be_read_while_a_prune_holds_the_repository():
    """A restore's plan reads the description, and a prune can take hours."""
    target = Memory()
    stored = Restic(target, "key").store("v.tar", ["b1"], write(DATA), 60, new=True)
    held, done, freed = threading.Event(), threading.Event(), []

    def hold():
        held.set()
        done.wait(60)
    target.on_lock = hold
    pruning = threading.Thread(target=lambda: freed.append(Restic(target, "key").prune(60)))
    # `unlock` takes no lock, so the first one is the prune's.
    pruning.start()
    try:
        assert held.wait(30)
        assert read(Restic(target, "key"), stored) == DATA
        assert set(names(Restic(target, "key"))) == {stored.id}
    finally:
        done.set()
        pruning.join(60)
    assert freed == [0]


@pytest.mark.parametrize("ask", [
    lambda engine: engine.snapshots(60), lambda engine: engine.forget(["0" * 64], 60),
    lambda engine: engine.store("v.tar", [], write(b"x"), 60, new=False)],
    ids=["snapshots", "forget", "store"])
def test_no_repository_is_not_an_empty_one(ask):
    """The disk may not be mounted: whoever asks knows whether something should be there."""
    target = Memory()
    engine = Restic(target, "key")
    with pytest.raises(NoRepository):
        ask(engine)
    assert engine.prune(60) == 0
    assert target.files == {}                   # and none is made


@pytest.mark.parametrize("ask", [
    lambda engine: engine.snapshots(60), lambda engine: engine.prune(60),
    lambda engine: engine.forget(["0" * 64], 60)], ids=["snapshots", "prune", "forget"])
def test_a_target_that_does_not_answer_is_not_an_empty_one(ask, monkeypatch):
    monkeypatch.setattr(restic_server, "GIVE_UP_AFTER", 2)
    target = Memory()
    Restic(target, "key").store("v.tar", [], write(b"x"), 60, new=True)
    target.down = True
    with pytest.raises(EngineError, match="the disk is full"):
        ask(Restic(target, "key"))


@pytest.mark.parametrize("ask", [
    lambda engine, stored: engine.store("v.tar", [], write(b"y"), 60, new=True),
    lambda engine, stored: engine.prune(60),
    lambda engine, stored: engine.forget([stored.id], 60)], ids=["store", "prune", "forget"])
def test_a_command_waits_for_somebody_who_uses_the_repository(ask):
    """Such as a person who runs restic there by hand, for a few seconds."""
    target = Memory()
    stored = Restic(target, "key").store("v.tar", [], write(b"x"), 60, new=True)
    held, done, failed = threading.Event(), threading.Event(), []
    target.on_lock = lambda: (held.set(), done.wait(60))
    other = threading.Thread(target=lambda: Restic(target, "key").prune(60))
    other.start()

    def asking():
        try:
            ask(Restic(target, "key"), stored)
        except EngineError as error:
            failed.append(error)
    asks = threading.Thread(target=asking)
    try:
        assert held.wait(30)
        asks.start()
        asks.join(3)
        assert asks.is_alive() and not failed
    finally:
        done.set()
        other.join(60)
    asks.join(60)
    assert not asks.is_alive() and not failed


def test_a_lock_of_another_host_is_told_as_what_it_is(monkeypatch):
    """corral cannot know whether that restic is alive."""
    target = Memory()
    Restic(target, "key").store("v.tar", [], write(b"x"), 60, new=True)
    monkeypatch.setattr(restic, "_WAIT", ())
    held, done = threading.Event(), threading.Event()
    target.on_lock = lambda: (held.set(), done.wait(60))
    other = threading.Thread(target=lambda: Restic(target, "key").prune(60))
    other.start()
    try:
        assert held.wait(30)
        with pytest.raises(EngineError, match="another restic holds the repository"):
            Restic(target, "key").prune(60)
    finally:
        done.set()
        other.join(60)
