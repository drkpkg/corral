"""
restic's REST protocol answered with a BackupTarget (ADR 0020), so restic reaches every kind of
target and never sees a credential. It listens on a unix socket in a private directory, for as
long as one command runs.

The files keep the layout restic uses by itself (`data/ab/abcd...`), so a copy of the target can
be read with restic alone.
"""

import json
import logging
import re
import socketserver
import tempfile
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlsplit

from domains.backups.port import BackupTarget, MissingFile, TargetError

log = logging.getLogger(__name__)

_FILE = re.compile(r"/(?:(data|keys|locks|snapshots|index)/([0-9a-f]{64})|config)")
_LIST = re.compile(r"/(data|keys|locks|snapshots|index)/")
_RANGE = re.compile(r"bytes=(\d+)-(\d*)")
_LISTING = "application/vnd.x.restic.rest.v2"
# restic asks again for up to 15 minutes. A target that fails this many times in a row is down.
GIVE_UP_AFTER = 6


def _path(url: str) -> str | None:
    match = _FILE.fullmatch(url)
    if match is None:
        return None
    kind, name = match.groups()
    if kind is None:
        return "config"
    return f"data/{name[:2]}/{name}" if kind == "data" else f"{kind}/{name}"


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: "ResticServer"

    def address_string(self) -> str:
        return "restic"

    def log_message(self, *args) -> None:
        pass

    def _answer(self, status: int, body: bytes = b"", *, length: int | None = None,
                kind: str = "application/octet-stream") -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body) if length is None else length))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _handle(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        url = urlsplit(self.path)
        try:
            status, answer, extra = self._do(url.path, url.query, body)
        except MissingFile:
            status, answer, extra = 404, b"", {}
        except TargetError as error:
            self.server.failed(str(error))
            status, answer, extra = 500, b"", {}
        else:
            self.server.worked()
        self._answer(status, answer, **extra)

    do_GET = do_HEAD = do_POST = do_DELETE = _handle

    def _do(self, path: str, query: str, body: bytes) -> tuple[int, bytes, dict]:
        target = self.server.target
        if path == "/" and self.command == "POST" and query == "create=true":
            return 200, b"", {}                 # a target makes its folders as it needs them
        listed = _LIST.fullmatch(path)
        if listed and self.command == "GET":
            entries = [{"name": e.path.rpartition("/")[2], "size": e.size}
                       for e in target.list(listed.group(1))]
            return 200, json.dumps(entries).encode(), {"kind": _LISTING}
        file = _path(path)
        if file is None:
            return 400, b"", {}
        if self.command == "POST":
            target.put(file, body)
        elif self.command == "DELETE":
            target.delete(file)
        elif self.command == "HEAD":
            return 200, b"", {"length": target.size(file)}
        else:
            wanted = _RANGE.fullmatch(self.headers.get("Range") or "")
            if wanted is None:
                return 200, target.get(file), {}
            start, end = int(wanted[1]), wanted[2]
            return 206, target.get(file, start, int(end) - start + 1 if end else None), {}
        return 200, b"", {}


class ResticServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    """A context manager. `give_up` is called once the target has stopped answering."""

    daemon_threads = True
    block_on_close = False

    def __init__(self, target: BackupTarget, give_up: Callable[[], None]):
        self.target = target
        self.error: str | None = None           # why the target failed last, if it still does
        self._give_up = give_up
        self._failures = 0
        self._lock = threading.Lock()
        self._directory = tempfile.TemporaryDirectory(prefix="corral-restic-")   # mode 0700
        self.socket_path = str(Path(self._directory.name) / "s")
        try:
            super().__init__(self.socket_path, _Handler)
        except BaseException:
            self._directory.cleanup()
            raise

    @property
    def url(self) -> str:
        return f"rest:http+unix://{self.socket_path}:/"

    def failed(self, error: str) -> None:
        with self._lock:
            self.error = error
            self._failures += 1
            down = self._failures == GIVE_UP_AFTER
        log.warning("backup target: %s", error)
        if down:
            self._give_up()

    def worked(self) -> None:
        with self._lock:
            self.error, self._failures = None, 0

    def handle_error(self, request, client_address) -> None:
        log.debug("restic closed its connection", exc_info=True)

    def __enter__(self):
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.05},
                         daemon=True).start()
        return self

    def __exit__(self, *exc) -> None:
        self.shutdown()
        self.server_close()
        self._directory.cleanup()
