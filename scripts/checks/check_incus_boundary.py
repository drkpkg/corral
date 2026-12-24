#!/usr/bin/env python3
"""
Only `backend/infrastructure/incus/` talks to Incus, and only the backup engine runs a process.

ADR 0002: corral talks to the REST API with its client certificate, never through the `incus`
CLI and never through `subprocess`. In OSaaS, secrets passed as `--config environment.K=V` were
visible in `ps`, and omitting `--project` silently used `default`. This makes the rule structural:

* no backend module outside tests imports `subprocess` or `pty`, or calls `os.system`,
  `os.popen`, `os.spawn*`, `os.exec*` or `asyncio.create_subprocess_*`. The one exception is
  `infrastructure/restic.py` (ADR 0020), which may import `subprocess` and nothing else of these;
* no backend module outside `infrastructure/incus/` holds an Incus API path (`/1.0`,
  `/1.0/...`) or the Incus unix socket path. Tests are exempt: a test that fakes Incus has to
  name the routes it fakes.
* no backend module outside `infrastructure/kerberos.py` imports `gssapi` (ADR 0011). Tests are
  exempt: they make tickets to present.

Negative control: tests/test_check_incus_boundary.py adds a module that imports subprocess and
one that builds `/1.0/instances` outside the client, and expects both reported. It also expects a
process run by a module beside the exception to be reported.

Run: make check-incus-boundary
"""

import ast
import re
import sys

from _repo import repo_from_argv

PROCESS_MODULES = {"subprocess", "pty"}
PROCESS_CALLS = re.compile(r"^(os\.(system|popen|spawn\w*|exec\w*)|"
                           r"asyncio\.create_subprocess_\w+)$")
INCUS_STRING = re.compile(r"^/1\.0(/|$|\?)|incus/unix\.socket")
CLIENT_DIR = ("backend", "infrastructure", "incus")
ENGINE_MODULE = ("backend", "infrastructure", "restic.py")
KERBEROS_MODULE = ("backend", "infrastructure", "kerberos.py")


def _dotted(node) -> str:
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    return node.id if isinstance(node, ast.Name) else ""


def main(argv=None) -> int:
    repo = repo_from_argv(argv)
    problems, scanned = [], 0
    for path in sorted((repo / "backend").rglob("*.py")):
        rel = path.relative_to(repo)
        parts = rel.parts
        if ".venv" in parts or "migrations" in parts:
            continue
        scanned += 1
        in_tests = "tests" in parts
        in_client = parts[: len(CLIENT_DIR)] == CLIENT_DIR
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            where = f"{rel.as_posix()}:{getattr(node, 'lineno', '?')}"
            if not in_tests:
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == "subprocess" and parts == ENGINE_MODULE:
                            continue
                        if alias.name.split(".")[0] in PROCESS_MODULES:
                            problems.append(f"{where}: imports {alias.name}")
                elif isinstance(node, ast.ImportFrom) and node.module \
                        and node.module.split(".")[0] in PROCESS_MODULES:
                    problems.append(f"{where}: imports from {node.module}")
                elif isinstance(node, ast.Call) and PROCESS_CALLS.match(_dotted(node.func)):
                    problems.append(f"{where}: calls {_dotted(node.func)}")
                if parts != KERBEROS_MODULE and (
                        (isinstance(node, ast.Import)
                         and any(a.name.split(".")[0] == "gssapi" for a in node.names))
                        or (isinstance(node, ast.ImportFrom) and node.module
                            and node.module.split(".")[0] == "gssapi")):
                    problems.append(f"{where}: imports gssapi outside "
                                    f"backend/infrastructure/kerberos.py")
            if (not in_client and not in_tests and isinstance(node, ast.Constant)
                    and isinstance(node.value, str) and INCUS_STRING.search(node.value)):
                problems.append(f"{where}: Incus API path {node.value!r} outside "
                                f"backend/infrastructure/incus/")
    if scanned == 0:
        print("check-incus-boundary: scanned no backend modules", file=sys.stderr)
        return 1
    if problems:
        print("check-incus-boundary: only backend/infrastructure/incus/ talks to Incus, "
              "and only infrastructure/restic.py runs a process (ADR 0002, ADR 0020)\n",
              file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    print(f"check-incus-boundary: OK ({scanned} modules)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
