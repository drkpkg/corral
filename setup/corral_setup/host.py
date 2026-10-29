"""
Everything setup does to the host goes through Host. Commands get an argv list and never a
shell string; secrets go on stdin, never in argv.
"""

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass


class CommandFailed(Exception):
    def __init__(self, argv, result):
        super().__init__(f"{argv[0]} exited {result.returncode}: "
                         f"{(result.stderr or result.stdout).strip()[-400:]}")
        self.result = result


@dataclass
class Result:
    returncode: int
    stdout: str
    stderr: str


class Host:
    def run(self, argv: list[str], *, input: str | None = None, check: bool = True,
            env: dict | None = None, timeout: float = 600) -> Result:
        # stdin is /dev/null unless there is input: `incus storage create`, `incus launch` and
        # others read YAML from a stdin that is not a terminal, and wait forever for its end.
        try:
            completed = subprocess.run(argv, input=input, capture_output=True, text=True,
                                       stdin=None if input is not None else subprocess.DEVNULL,
                                       timeout=timeout, env={**os.environ, **(env or {})})
        except FileNotFoundError:
            raise CommandFailed(argv, Result(127, "", f"{argv[0]} is not installed")) from None
        result = Result(completed.returncode, completed.stdout, completed.stderr)
        if check and completed.returncode != 0:
            raise CommandFailed(argv, result)
        return result

    def which(self, name: str) -> str | None:
        return shutil.which(name)

    def exists(self, path: str) -> bool:
        return os.path.exists(path)

    def read(self, path: str) -> str:
        with open(path) as handle:
            return handle.read()

    def write(self, path: str, text: str, mode: int = 0o644, owner: str = "root",
              group: str = "root") -> None:
        """Atomically, with the mode set before the content lands (a secret is never readable
        by others, even for a moment)."""
        directory = os.path.dirname(path)
        os.makedirs(directory, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(dir=directory, prefix=".corral-setup-")
        try:
            os.fchmod(descriptor, mode)
            shutil.chown(temporary, owner, group)
            with os.fdopen(descriptor, "w") as handle:
                handle.write(text)
            os.replace(temporary, path)
        except BaseException:
            if os.path.exists(temporary):
                os.unlink(temporary)
            raise

    def device_of(self, path: str) -> int:
        return os.stat(path).st_dev

    def free_bytes(self, path: str) -> int:
        stats = os.statvfs(path)
        return stats.f_bavail * stats.f_frsize

    def apt_install(self, packages: list[str], debconf: str | None = None) -> None:
        if debconf:
            self.run(["debconf-set-selections"], input=debconf)
        self.run(["apt-get", "update", "-qq"])
        self.run(["apt-get", "install", "-y", "-qq", "--no-install-recommends", *packages],
                 env={"DEBIAN_FRONTEND": "noninteractive"})

    def package_installed(self, package: str) -> bool:
        result = self.run(["dpkg-query", "-W", "-f=${Status}", package], check=False)
        return result.returncode == 0 and "install ok installed" in result.stdout
