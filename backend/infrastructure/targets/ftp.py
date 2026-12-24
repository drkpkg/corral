"""FTP, and FTP over explicit TLS."""

import contextlib
import ftplib
import io
import math
import ssl
import threading
import time
from collections.abc import Iterator
from datetime import datetime

from domains.backups.port import Entry, Field, MissingFile, Swept, TargetError, clean_path

_TIMEOUT = 30
_PART = ".part"                     # what a file is called until all of it is there
_CLOCK = "corral-clock"             # written and removed by `sweep`, to learn the server's time
_LOGIN = (Field("host"), Field("port", type="number", required=False, default=21),
          Field("user"), Field("password", secret=True))


class _ResumingTls(ftplib.FTP_TLS):
    """The data channel resumes the control channel's TLS session, as vsftpd asks by default
    (`require_ssl_reuse`). ftplib opens a new one, and the server resets it."""

    def ntransfercmd(self, cmd, rest=None):
        connection, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            connection = self.context.wrap_socket(connection, server_hostname=self.host,
                                                  session=self.sock.session)
        return connection, size


def _in_time(deadline: float) -> None:
    if time.monotonic() > deadline:
        raise TargetError("it took longer than its time limit")


class FtpTarget:
    FIELDS = _LOGIN

    @staticmethod
    def insecure(settings: dict) -> bool:
        return True

    def __init__(self, settings: dict, prefix: str):
        self._settings = settings
        self._prefix = prefix
        self._lock = threading.Lock()       # one control connection carries one command at a time
        self._ftp: ftplib.FTP | None = None
        self._made: set[str] = set()
        self._mlsd = False

    def _client(self) -> ftplib.FTP:
        return ftplib.FTP(timeout=_TIMEOUT)

    def _secure_data(self, ftp) -> None:
        pass

    def _connection(self) -> ftplib.FTP:
        if self._ftp is None:
            ftp = self._client()
            try:
                ftp.connect(self._settings["host"], int(self._settings.get("port") or 21))
                ftp.login(self._settings["user"], self._settings["password"])
                self._secure_data(ftp)
                ftp.voidcmd("TYPE I")
                try:
                    self._mlsd = "MLST" in ftp.sendcmd("FEAT").upper()
                except ftplib.error_perm:
                    self._mlsd = False
            except BaseException:
                ftp.close()
                raise
            self._ftp = ftp
        return self._ftp

    def _drop(self) -> None:
        if self._ftp is not None:
            self._ftp.close()
            self._ftp = None

    def _run(self, what: str, action):
        """`action(ftp)`, once more on a new connection when a kept one had died. Every action
        reaches the same state when it runs twice."""
        with self._lock:
            kept = self._ftp is not None
            while True:
                try:
                    return action(self._connection())
                except TargetError:
                    raise
                except ftplib.error_perm as error:
                    raise TargetError(f"{what}: {error}") from None
                except (*ftplib.all_errors, ValueError) as error:
                    self._drop()
                    if not kept:
                        raise TargetError(f"{what}: {type(error).__name__}: {error}") from None
                    kept = False

    def _full(self, path: str) -> str:
        return f"{self._prefix}/{clean_path(path)}"

    def _make_directories(self, ftp, full: str) -> None:
        parts = full.split("/")[:-1]
        for depth in range(1, len(parts) + 1):
            directory = "/".join(parts[:depth])
            if directory in self._made:
                continue
            with contextlib.suppress(ftplib.error_perm):    # there already, or STOR says why not
                ftp.mkd(directory)
            self._made.add(directory)

    def put(self, path: str, data: bytes) -> None:
        full = self._full(path)
        part = f"{full}{_PART}"

        def action(ftp):
            self._make_directories(ftp, full)
            try:
                ftp.storbinary(f"STOR {part}", io.BytesIO(data), blocksize=1 << 18)
            except ftplib.error_perm:
                self._made.clear()          # a directory may have been removed meanwhile
                raise
            stored = ftp.size(part)
            if stored != len(data):
                raise TargetError(f"put {path}: {stored} of {len(data)} bytes were stored")
            try:
                ftp.rename(part, full)
            except ftplib.error_perm:       # some servers do not rename over a file
                ftp.delete(full)
                ftp.rename(part, full)
        self._run(f"put {path}", action)

    def _size(self, ftp, path: str) -> int:
        full = self._full(path)
        ftp.voidcmd("TYPE I")           # a listing leaves the connection in ASCII
        try:
            size = ftp.size(full)
        except ftplib.error_perm as error:
            directory, _, name = full.rpartition("/")
            if name not in self._names(ftp, directory):
                raise MissingFile(f"{path}: not found") from None
            raise TargetError(f"size {path}: {error}") from None
        if size is None:
            raise TargetError(f"size {path}: the server does not report it")
        return size

    def size(self, path: str) -> int:
        return self._run(f"size {path}", lambda ftp: self._size(ftp, path))

    def get(self, path: str, start: int = 0, length: int | None = None) -> bytes:
        def action(ftp):
            size = self._size(ftp, path)
            wanted = max(0, size - start if length is None else min(length, size - start))
            if not wanted:
                return b""
            data = bytearray()
            connection = ftp.transfercmd(f"RETR {self._full(path)}", rest=start or None)
            with connection:
                while len(data) < wanted:
                    block = connection.recv(min(1 << 18, wanted - len(data)))
                    if not block:
                        break
                    data += block
            try:
                ftp.voidresp()
            except (ftplib.error_temp, ftplib.error_perm):
                if start + wanted == size:
                    raise               # otherwise the transfer was cut short on purpose
            if len(data) != wanted:
                raise TargetError(f"get {path}: {len(data)} of {wanted} bytes arrived")
            return bytes(data)
        return self._run(f"get {path}", action)

    def _read_directory(self, ftp, directory: str) -> list[tuple[str, bool, int]]:
        """(name, is a directory, size) for each entry."""
        if self._mlsd:
            return [(name, facts["type"] == "dir", int(facts.get("size", 0)))
                    for name, facts in ftp.mlsd(directory, facts=["type", "size"])
                    if facts.get("type") in ("file", "dir")]
        lines: list[str] = []
        reply = ftp.retrlines(f"LIST {directory}", lines.append)
        if "failed" in reply.lower():       # vsftpd: "226 Transfer done (but failed to open ...)"
            raise ftplib.error_perm(reply)
        entries = []
        for line in lines:
            parts = line.split(None, 8)
            if line.startswith("total "):
                continue
            if len(parts) != 9 or line[0] not in "-dl" or not parts[4].isdigit():
                raise TargetError(f"list: the server's listing is not understood: {line[:80]!r}")
            if line[0] != "l" and parts[8] not in (".", ".."):
                entries.append((parts[8], line[0] == "d", int(parts[4])))
        return entries

    def _entries(self, ftp, directory: str) -> list[tuple[str, bool, int]]:
        """Empty only when the directory is known not to exist. Servers answer the same to
        that and to a directory they will not show, so its parent says which it was."""
        try:
            return self._read_directory(ftp, directory)
        except ftplib.error_perm as error:
            parent, _, name = directory.rpartition("/")
            if directory == "." or name in self._names(ftp, parent or "."):
                raise TargetError(f"list {directory}: {error}") from None
            return []

    def _names(self, ftp, directory: str) -> set[str]:
        return {name for name, _, _ in self._entries(ftp, directory)}

    def _walk(self, ftp, directory: str,
              deadline: float = math.inf) -> Iterator[tuple[str, int]]:
        """(full path, size) of every file under it, the unfinished ones too."""
        pending = [directory]
        while pending:
            current = pending.pop()
            _in_time(deadline)
            for name, is_directory, size in self._entries(ftp, current):
                full = f"{current}/{name}"
                if is_directory:
                    pending.append(full)
                else:
                    yield full, size

    def list(self, directory: str) -> Iterator[Entry]:
        def action(ftp):
            return [Entry(full.removeprefix(f"{self._prefix}/"), size)
                    for full, size in self._walk(ftp, self._full(directory))
                    if not full.endswith(_PART)]
        yield from self._run(f"list {directory}", action)

    def _modified(self, ftp, full: str) -> datetime | None:
        """When the server says it was written. Which zone that is in is not known: vsftpd may
        answer in local time (lab/README.md), so two answers are compared with each other."""
        try:
            stamp = ftp.sendcmd(f"MDTM {full}").split()[-1]
            return datetime.strptime(stamp.partition(".")[0], "%Y%m%d%H%M%S")
        except (ftplib.error_perm, ValueError):
            return None

    def sweep(self, older_than: float, timeout: float) -> Swept:
        deadline = time.monotonic() + timeout
        self.put(_CLOCK, b"")

        def action(ftp):
            now, removed, kept = self._modified(ftp, self._full(_CLOCK)), 0, 0
            for full in [f for f, _ in self._walk(ftp, self._prefix, deadline)
                         if f.endswith(_PART)]:
                _in_time(deadline)
                written = self._modified(ftp, full)
                if now is None or written is None \
                        or (now - written).total_seconds() <= older_than:
                    kept += 1
                    continue
                ftp.delete(full)
                removed += 1
            return Swept(removed, kept)
        try:
            return self._run("sweep", action)
        finally:
            self.delete(_CLOCK)

    def delete(self, path: str) -> None:
        def action(ftp):
            try:
                ftp.delete(self._full(path))
            except ftplib.error_perm:
                try:
                    self._size(ftp, path)
                except MissingFile:
                    return
                raise
        self._run(f"delete {path}", action)

    def close(self) -> None:
        with self._lock:
            self._drop()


class FtpsTarget(FtpTarget):
    FIELDS = (*_LOGIN, Field("ca", type="pem", required=False))

    @staticmethod
    def insecure(settings: dict) -> bool:
        return False

    def _client(self) -> ftplib.FTP:
        try:
            context = ssl.create_default_context(cadata=self._settings.get("ca") or None)
        except (ssl.SSLError, ValueError):
            raise TargetError("ca: expected a certificate in PEM") from None
        return _ResumingTls(context=context, timeout=_TIMEOUT)

    def _secure_data(self, ftp) -> None:
        ftp.prot_p()
