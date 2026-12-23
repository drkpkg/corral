"""
restic, the one implementation of BackupEngine (ADR 0020), and the only module of the backend
that runs a process (make check-incus-boundary). The password goes in the environment and the
data through a pipe: argv carries neither.
"""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

from domains.backups.port import (
    BackupTarget,
    Damaged,
    EngineError,
    NoRepository,
    Snapshot,
    Stored,
)
from infrastructure.restic_server import ResticServer

# restic's exit codes, and what they mean here: its own last line for these is a hint for a
# terminal (lab/README.md, "Schedule, `pre` and prune for backups").
_FAILED = 1
_NO_REPOSITORY = 10
_LOCKED = 11
_MEANS = {
    _NO_REPOSITORY: "there is no repository there",
    _LOCKED: "another restic holds the repository. If none is running, one on another host left "
             "its lock, and `restic unlock --remove-all` removes it",
}
_SHORT = 900                    # seconds, for the commands that carry no volume
# Somebody may be reading the repository with restic alone. corral's own reads take no lock.
_WAIT = ("--retry-lock", "1m")
_IDS = 500                      # snapshots named in one command


def _binary() -> str:
    """Beside the interpreter: the package and `make install` both put it there."""
    return str(Path(sys.executable).parent / "restic")


class _Process:
    """One restic command, its server and its time limit."""

    def __init__(self, target: BackupTarget, password: str | None, args: list[str],
                 timeout: float, **pipes):
        self._timed_out = False
        self.answered = False       # once finished: the target did, to the end of the command
        self._process: subprocess.Popen | None = None
        self._errors = tempfile.TemporaryFile()
        self._server = ResticServer(target, self.kill)
        # Nothing of corral's own environment: it holds the key of every stored credential.
        # No cache either: what is read back has to come from the target.
        environment = {"PATH": os.environ.get("PATH", ""), "HOME": "/nonexistent",
                       "RESTIC_REPOSITORY": self._server.url}
        command = [_binary(), "--no-cache", *args]
        if password is None:
            command.insert(1, "--insecure-no-password")
        else:
            environment["RESTIC_PASSWORD"] = password
        self._server.__enter__()
        try:
            self._process = subprocess.Popen(       # noqa: S603 - a fixed program, no shell
                command, env=environment, stderr=self._errors, **pipes)
        except OSError as error:
            self._close()
            raise EngineError(f"restic could not be run: {error.strerror}") from None
        self._timer = threading.Timer(timeout, self._expire)
        self._timer.daemon = True
        self._timer.start()

    @property
    def stdin(self) -> BinaryIO:
        return self._process.stdin

    @property
    def stdout(self) -> BinaryIO:
        return self._process.stdout

    def _expire(self) -> None:
        self._timed_out = True
        self.kill()

    def kill(self) -> None:
        if self._process is not None:
            self._process.kill()

    def _close(self) -> None:
        self._server.__exit__(None, None, None)
        self._errors.close()

    def finish(self) -> tuple[int, str]:
        """(exit code, why it failed)."""
        try:
            code = self._process.wait()
            self._timer.cancel()
            self.answered = not self._timed_out and self._server.error is None
            if self._timed_out:
                return code, "it took longer than its time limit"
            if self._server.error:
                return code, self._server.error
            if code in _MEANS:
                return code, _MEANS[code]
            self._errors.seek(0)
            return code, _reason(self._errors.read()) or f"restic ended with code {code}"
        finally:
            for pipe in (self._process.stdin, self._process.stdout):
                if pipe is not None:
                    try:
                        pipe.close()
                    except OSError:
                        pass
            self._close()


def _reason(stderr: bytes) -> str:
    """The last thing restic said. With --json its errors are JSON objects."""
    lines = [line for line in stderr.decode(errors="replace").splitlines() if line.strip()]
    if not lines:
        return ""
    try:
        said = json.loads(lines[-1])
        return str(said.get("message") or said.get("error", {}).get("message") or lines[-1])[:500]
    except (ValueError, AttributeError):
        return lines[-1][:500]


class Restic:
    """One repository: `target`, opened where the repository is, and its password (None: the
    files are readable without one). It closes the target."""

    def __init__(self, target: BackupTarget, password: str | None):
        self._target = target
        self._password = password

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self._target.close()

    def _start(self, args: list[str], timeout: float, **pipes) -> _Process:
        return _Process(self._target, self._password, args, timeout, **pipes)

    def _run(self, args: list[str], timeout: float = _SHORT) -> tuple[int, str, bytes]:
        """(exit code, why it failed, what it printed)."""
        with tempfile.TemporaryFile() as output:
            process = self._start(args, timeout, stdin=subprocess.DEVNULL, stdout=output)
            code, why = process.finish()
            output.seek(0)
            return code, why, output.read()

    def _open(self) -> bool:
        """Whether there is a repository, with no lock of a dead restic of this host. `unlock`
        comes before anything else: every other command stops at a lock, and a prune that was
        killed leaves one that nobody else may share."""
        code, why, _ = self._run(["unlock"])
        if code not in (0, _NO_REPOSITORY):
            raise EngineError(f"the repository could not be opened: {why}")
        return code == 0

    def store(self, name: str, tags: list[str], write: Callable[[BinaryIO], None],
              timeout: float, *, new: bool) -> Stored:
        if not self._open():
            if not new:
                raise NoRepository(_MEANS[_NO_REPOSITORY])
            code, why, _ = self._run(["init"])
            if code != 0:
                raise EngineError(f"the repository could not be made: {why}")
        with tempfile.TemporaryFile() as output:
            args = ["backup", "--stdin", "--stdin-filename", name, "--host", "corral", "--json",
                    "--quiet", *_WAIT]
            for tag in tags:
                args += ["--tag", tag]
            process = self._start(args, timeout, stdin=subprocess.PIPE, stdout=output)
            try:
                write(process.stdin)
                process.stdin.close()
            except BrokenPipeError:             # restic ended first, and says why below
                process.kill()
            except BaseException:
                # Killed before its input ends: at the end it would keep what it had.
                process.kill()
                process.finish()
                raise
            code, why = process.finish()
            if code != 0:
                raise EngineError(f"restic could not store {name}: {why}")
            output.seek(0)
            for line in output.read().splitlines():
                said = json.loads(line)
                if said.get("message_type") == "summary" and said.get("snapshot_id"):
                    return Stored(said["snapshot_id"], int(said.get("data_added_packed")
                                                           or said.get("data_added") or 0))
        raise EngineError(f"restic did not say what it stored for {name}")

    @contextmanager
    def read(self, stored: str, name: str, timeout: float) -> Iterator[BinaryIO]:
        # No lock: a restore plan reads a description while a prune holds the repository.
        process = self._start(["dump", "--no-lock", stored, name], timeout,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
        try:
            yield process.stdout
        except BaseException:
            process.kill()
            process.finish()
            raise
        if process.stdout.read(1):              # the caller stopped early, which proves nothing
            process.kill()
            process.finish()
            raise EngineError(f"{name} was not read to its end")
        code, why = process.finish()
        if code != 0:
            # A restic that was stopped, found a lock or had no repository read nothing wrong.
            damaged = code == _FAILED and process.answered
            raise (Damaged if damaged else EngineError)(f"restic could not read {name}: {why}")

    def snapshots(self, timeout: float) -> list[Snapshot]:
        code, why, said = self._run(["snapshots", "--json", "--no-lock"], timeout)
        if code == _NO_REPOSITORY:
            raise NoRepository(why)
        if code != 0:
            raise EngineError(f"restic could not list what it keeps: {why}")
        return [Snapshot(s["id"], tuple(s.get("tags") or ())) for s in json.loads(said) or ()]

    def forget(self, stored: list[str], timeout: float) -> None:
        deadline = time.monotonic() + timeout
        # restic forgets none of the ids it is given when one of them is gone.
        there = {s.id for s in self.snapshots(timeout)}
        named = [id_ for id_ in dict.fromkeys(stored) if id_ in there]
        if not named or not self._open():
            return
        for start in range(0, len(named), _IDS):
            code, why, _ = self._run(["forget", "--json", *_WAIT, *named[start:start + _IDS]],
                                     max(1.0, deadline - time.monotonic()))
            if code != 0:
                raise EngineError(f"restic could not forget what it was told to: {why}")

    def prune(self, timeout: float) -> int:
        if not self._open():
            return 0
        code, why, said = self._run(["prune", "--json", *_WAIT], timeout)
        if code != 0:
            raise EngineError(f"restic could not prune: {why}")
        for line in said.splitlines():
            told = json.loads(line)
            if told.get("message_type") == "summary":
                return int(told["bytes"]["remove_total"])
        raise EngineError("restic did not say what it pruned")
