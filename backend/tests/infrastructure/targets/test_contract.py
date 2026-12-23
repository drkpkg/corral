"""What every kind of backup target has to do (ADR 0020), over real servers."""

import ftplib
import os
import time
from types import SimpleNamespace

import pytest

from domains.backups.port import Entry, MissingFile, Swept, TargetError
from domains.backups.targets import check
from infrastructure.targets import KINDS, ftp, open_target
from tests.infrastructure.targets import servers

ADAPTERS = ("s3", "ftps", "ftp", "ftp-without-mlsd")


@pytest.fixture
def ftp_root(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    return root


@pytest.fixture(params=ADAPTERS)
def target(request, tmp_path, ftp_root):
    server = None
    if request.param == "s3":
        kind, settings = "s3", servers.bucket()
    elif request.param == "ftps":
        certfile, pem = servers.certificate(tmp_path)
        server = servers.Ftp(ftp_root, certfile=certfile)
        kind, settings = "ftps", server.settings(ca=pem)
    else:
        server = servers.Ftp(ftp_root, mlsd=request.param == "ftp")
        kind, settings = "ftp", server.settings()
    opened = open_target(kind, settings, "nas/corral")
    yield opened
    opened.close()
    if server:
        server.stop()


def test_every_kind_is_under_the_contract():
    assert set(KINDS) <= set(ADAPTERS)


def test_it_passes_its_own_check(target):
    check(target)


def test_a_file_comes_back_whole_and_by_range(target):
    data = bytes(range(256)) * 12000            # 3 MB: more than one block
    target.put("data/ab/file", data)
    assert target.size("data/ab/file") == len(data)
    assert target.get("data/ab/file") == data
    assert target.get("data/ab/file", 5, 10) == data[5:15]
    assert target.get("data/ab/file", len(data) - 4) == data[-4:]
    assert target.get("data/ab/file", len(data) - 4, 100) == data[-4:]
    assert target.get("data/ab/file", 7, 0) == b""
    assert target.get("data/ab/file") == data   # still usable after a transfer cut short


def test_a_second_put_replaces_the_file(target):
    target.put("config", b"one, longer")
    target.put("config", b"two")
    assert target.get("config") == b"two"
    assert target.size("config") == 3


def test_an_empty_file(target):
    target.put("empty", b"")
    assert target.size("empty") == 0
    assert target.get("empty") == b""


def test_a_missing_file_is_missing_and_already_deleted(target):
    target.put("data/there", b"x")
    for path in ("data/other", "nowhere/at/all"):
        with pytest.raises(MissingFile):
            target.size(path)
        with pytest.raises(MissingFile):
            target.get(path)
        target.delete(path)


def test_the_listing_goes_down_and_stays_inside_the_directory(target):
    for path in ("data/a/1", "data/b/22", "data/3", "database/4"):
        target.put(path, path.encode())
    assert sorted(target.list("data"), key=lambda e: e.path) == [
        Entry("data/3", 6), Entry("data/a/1", 8), Entry("data/b/22", 9)]
    target.delete("data/a/1")
    assert "data/a/1" not in [e.path for e in target.list("data")]


def test_a_listing_does_not_change_how_the_next_file_is_read(target):
    data = b"\n\r\n" * 500
    target.put("keys/one", data)
    assert list(target.list("keys")) == [Entry("keys/one", len(data))]
    assert target.size("keys/one") == len(data)
    list(target.list("keys"))
    assert target.get("keys/one") == data


def test_a_directory_that_does_not_exist_is_empty(target):
    assert list(target.list("never/made")) == []


@pytest.mark.parametrize("path", ["../up", "a/../b", "/abs", "a//b", "", "a\r\nDELE b", ".hidden"])
def test_a_path_cannot_leave_the_prefix(target, path):
    with pytest.raises(ValueError):
        target.put(path, b"x")


def test_a_sweep_takes_only_what_a_cut_upload_left(target, ftp_root):
    for path in ("data/ab/file", "config", "index/part", "a.part.d/file"):
        target.put(path, path.encode())
    assert target.sweep(3600, 60) == Swept(removed=0, kept=0)
    assert sorted(e.path for e in target.list("data")) == ["data/ab/file"]
    for path in ("data/ab/file", "config", "index/part", "a.part.d/file"):
        assert target.get(path) == path.encode()
    with pytest.raises(MissingFile):
        target.size("corral-clock")


# -- FTP ---------------------------------------------------------------------------------

@pytest.fixture(params=[True, False], ids=["mlsd", "no mlsd"])
def swept(request, ftp_root):
    """An FTP target, and a way to leave a file of a certain age on it."""
    server = servers.Ftp(ftp_root, mlsd=request.param)
    target = ftp.FtpTarget(server.settings(), "nas/corral")
    target.put("data/ab/file", b"x")

    def leave(path, age):
        file = ftp_root / "nas" / "corral" / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"half")
        os.utime(file, (time.time() - age, time.time() - age))
        return file
    yield target, leave, server
    target.close()
    server.stop()


def test_an_old_unfinished_upload_is_removed_and_a_new_one_is_not(swept, ftp_root):
    target, leave, _ = swept
    old, new = leave("data/ab/one.part", 7200), leave("data/cd/two.part", 3000)
    whole = leave("data/ab/three", 7200)
    outside = leave("../other/data/four.part", 7200)
    assert target.sweep(3600, 60) == Swept(removed=1, kept=1)
    assert not old.exists() and new.exists() and whole.exists() and outside.exists()
    assert not list(ftp_root.rglob("corral-clock*"))


def test_the_age_is_by_the_servers_clock(swept, monkeypatch):
    """vsftpd answers in its local time. Beside corral's, a file of now would be hours old."""
    target, leave, server = swept
    monkeypatch.setenv("TZ", "America/La_Paz")
    time.tzset()
    try:
        server.handler.use_gmt_times = False
        old, new = leave("data/one.part", 7200), leave("data/two.part", 60)
        assert target.sweep(3600, 60) == Swept(removed=1, kept=1)
        assert not old.exists() and new.exists()
    finally:
        monkeypatch.undo()
        time.tzset()


def test_what_has_no_known_age_stays(swept):
    target, leave, server = swept
    file = leave("data/one.part", 7200)
    server.handler.proto_cmds = {name: value for name, value in server.handler.proto_cmds.items()
                                 if name != "MDTM"}
    assert target.sweep(3600, 60) == Swept(removed=0, kept=1) and file.exists()


def test_a_sweep_ends_at_its_time_limit(swept):
    """A server can answer each command in time, and there are some 260 folders to list."""
    target, leave, _ = swept
    with pytest.raises(TargetError, match="time limit"):
        target.sweep(3600, -1)                  # with nothing to remove, too
    file = leave("data/one.part", 7200)
    with pytest.raises(TargetError, match="time limit"):
        target.sweep(3600, -1)
    assert file.exists() and target.sweep(3600, 60).removed == 1


def test_a_sweep_ends_while_it_asks_for_the_age_of_each_file(swept, monkeypatch):
    target, leave, _ = swept
    files = [leave(f"data/{number}.part", 7200) for number in range(5)]
    now, asks = [0.0], target._modified

    def slow(*args):
        now[0] += 20
        return asks(*args)
    monkeypatch.setattr(ftp, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(target, "_modified", slow)
    with pytest.raises(TargetError, match="time limit"):
        target.sweep(3600, 50)
    assert len([file for file in files if file.exists()]) == 3


def test_ftps_resumes_the_session_on_the_data_channel(tmp_path, ftp_root):
    certfile, pem = servers.certificate(tmp_path)
    server = servers.Ftp(ftp_root, certfile=certfile)
    reused = []

    class Watched(ftp._ResumingTls):
        def ntransfercmd(self, cmd, rest=None):
            connection, size = super().ntransfercmd(cmd, rest)
            reused.append(connection.session_reused)
            return connection, size

    target = ftp.FtpsTarget(server.settings(ca=pem), "p")
    original, ftp._ResumingTls = ftp._ResumingTls, Watched
    try:
        target.put("a", b"x")
        assert target.get("a") == b"x"
    finally:
        ftp._ResumingTls = original
        target.close()
        server.stop()
    assert reused == [True, True]


def test_ftps_refuses_a_certificate_it_does_not_trust(tmp_path, ftp_root):
    certfile, _ = servers.certificate(tmp_path)
    server = servers.Ftp(ftp_root, certfile=certfile)
    try:
        with pytest.raises(TargetError, match="certificate verify failed"):
            ftp.FtpsTarget(server.settings(), "p").put("a", b"x")
    finally:
        server.stop()


def test_ftps_never_falls_back_to_clear_text(ftp_root):
    server = servers.Ftp(ftp_root)
    seen = []
    server.handler.on_login_failed = lambda self, user, password: seen.append(password)
    server.handler.on_login = lambda self, user: seen.append(user)
    try:
        with pytest.raises(TargetError):
            ftp.FtpsTarget(server.settings(), "p").put("a", b"x")
    finally:
        server.stop()
    assert seen == [] and list(ftp_root.iterdir()) == []


def test_a_dropped_connection_is_opened_again(ftp_root):
    server = servers.Ftp(ftp_root)
    target = ftp.FtpTarget(server.settings(), "p")
    try:
        target.put("a", b"x")
        target._ftp.sock.close()
        assert target.get("a") == b"x"
    finally:
        target.close()
        server.stop()


def test_an_upload_cut_short_leaves_no_file(ftp_root, monkeypatch):
    server = servers.Ftp(ftp_root)
    target = ftp.FtpTarget(server.settings(), "p")
    try:
        target.put("before", b"x")
        monkeypatch.setattr(ftplib.FTP, "size", lambda self, name: 1)
        with pytest.raises(TargetError, match="1 of 3 bytes"):
            target.put("a", b"xyz")
        assert [e.path for e in target.list("d")] == []
        assert not (ftp_root / "p" / "a").exists()
    finally:
        target.close()
        server.stop()


@pytest.mark.parametrize("mlsd", [True, False])
def test_a_directory_that_cannot_be_read_is_not_empty(ftp_root, mlsd):
    server = servers.Ftp(ftp_root, mlsd=mlsd)
    target = ftp.FtpTarget(server.settings(), "p")
    try:
        target.put("data/a", b"x")
        (ftp_root / "p" / "data").chmod(0)
        with pytest.raises(TargetError):
            list(target.list("data"))
    finally:
        (ftp_root / "p" / "data").chmod(0o700)
        target.close()
        server.stop()


def test_vsftpds_unreadable_directory_is_not_empty(ftp_root, monkeypatch):
    """It answers 226 to a listing it could not make."""
    server = servers.Ftp(ftp_root, mlsd=False)
    target = ftp.FtpTarget(server.settings(), "p")
    listing = ftplib.FTP.retrlines

    def as_vsftpd(self, command, callback=None):
        if command == "LIST p/data":
            return "226 Transfer done (but failed to open directory)."
        return listing(self, command, callback)

    try:
        target.put("data/a", b"x")
        monkeypatch.setattr(ftplib.FTP, "retrlines", as_vsftpd)
        with pytest.raises(TargetError, match="failed to open"):
            list(target.list("data"))
    finally:
        target.close()
        server.stop()


def test_a_wrong_password_is_an_error_that_does_not_show_it(ftp_root):
    server = servers.Ftp(ftp_root)
    server.handler.auth_failed_timeout = 0
    try:
        with pytest.raises(TargetError) as caught:
            ftp.FtpTarget({**server.settings(), "password": "not-the-one"}, "p").size("a")
        assert "530" in str(caught.value) and "not-the-one" not in str(caught.value)
    finally:
        server.stop()


# -- S3 ----------------------------------------------------------------------------------

def test_s3_over_http_has_to_be_asked_for():
    with pytest.raises(TargetError, match="allow_http"):
        open_target("s3", {**servers.S3, "bucket": "b", "allow_http": False}, "p")


def test_s3_errors_do_not_show_the_secret():
    settings = {**servers.bucket(), "secret_key": "wrong-secret-value"}
    with pytest.raises(TargetError) as caught:
        open_target("s3", settings, "p").put("a", b"x")
    assert "wrong-secret-value" not in str(caught.value)
