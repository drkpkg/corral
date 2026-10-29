#!/usr/bin/env python3
"""
Every source file must be in git. A file that is not is a file that does not exist yet.

Lifted from OSaaS (`check_tracked_sources.py`): a bare `instance/` line in .gitignore kept a
whole domain package, about 6,700 lines, out of git for the life of that project, and
nothing said a word, because `git status` is silent about ignored files.

Reported:
* ignored source files (the silent, total loss);
* untracked source files (`git add` them before committing);
* file names that are not ASCII.

Negative control: tests/test_check_tracked_sources.py ignores a source file with a bare pattern,
leaves another untracked, and expects both reported.

Run: make check-tracked-sources
"""

import subprocess
import sys

from _repo import repo_from_argv

SOURCE_ROOTS = ("backend", "cli", "scripts", "docs", "lab", "examples", "packaging", "setup",
                "frontend", "schema")
NOISE = {"__pycache__", ".venv", ".pytest_cache", ".ruff_cache", "htmlcov", "build", "dist",
         "node_modules", ".angular", "out-tsc"}
SOURCE_SUFFIXES = {".py", ".sh", ".md", ".yaml", ".yml", ".toml", ".ini", ".mako", ".cfg",
                   ".service", ".txt", ".json", ".ts", ".mjs", ".html", ".css", ".svg"}


def _git(repo, *args) -> list:
    out = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                         text=True).stdout
    return [line for line in out.splitlines() if line]


def _is_source(path: str) -> bool:
    parts = path.split("/")
    if parts[0] not in SOURCE_ROOTS or NOISE & set(parts) or parts[-1].endswith(".egg-info"):
        return False
    if any(part.endswith(".egg-info") for part in parts):
        return False
    name = parts[-1]
    return "." in name and "." + name.rsplit(".", 1)[1] in SOURCE_SUFFIXES


def main(argv=None) -> int:
    repo = repo_from_argv(argv)
    ignored = [p for p in _git(repo, "ls-files", "--others", "--ignored", "--exclude-standard")
               if _is_source(p)]
    untracked = [p for p in _git(repo, "ls-files", "--others", "--exclude-standard")
                 if _is_source(p)]
    non_ascii = [p for p in _git(repo, "ls-files") + untracked if not p.isascii()]
    for path in ignored:
        print(f"  ignored by .gitignore: {path}", file=sys.stderr)
    for path in untracked:
        print(f"  untracked (git add it): {path}", file=sys.stderr)
    for path in non_ascii:
        print(f"  name is not ASCII: {path}", file=sys.stderr)
    if ignored or untracked or non_ascii:
        return 1
    print("check-tracked-sources: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
