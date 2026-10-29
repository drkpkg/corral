#!/usr/bin/env python3
"""
A setting documented in corral.env.example has to reach the application, and a setting the
application reads has to be documented.

Lifted from OSaaS (`check_documented_settings.py`): `TRUSTED_PROXY_COUNT` was documented,
exported by deployments, and read by nothing, so the documented fix could not be switched on.
corral reads every setting in one place (`backend/config.py`), so the rule is simple: the names
in corral.env.example and the `CORRAL_*` string constants in backend code (not docstrings, not
tests) must be the same set.

Negative control: tests/test_check_settings.py documents a setting nothing reads, and reads one
nothing documents, and expects both reported.

Run: make check-settings
"""

import ast
import re
import sys

from _repo import repo_from_argv

NAME = re.compile(r"CORRAL_[A-Z0-9_]+")


def documented(repo) -> set:
    text = (repo / "corral.env.example").read_text()
    return set(re.findall(r"(?m)^(CORRAL_[A-Z0-9_]*)=", text))


def read_by_backend(repo) -> dict:
    """name -> files, for every CORRAL_* string literal that is code rather than a docstring."""
    names: dict = {}
    for path in sorted((repo / "backend").rglob("*.py")):
        parts = set(path.relative_to(repo).parts)
        if parts & {".venv", "tests", "migrations"}:
            continue
        tree = ast.parse(path.read_text())
        docstrings = {
            id(node.body[0].value) for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.body and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
        }
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                    and id(node) not in docstrings and NAME.fullmatch(node.value)):
                names.setdefault(node.value, set()).add(path.relative_to(repo).as_posix())
    return names


def main(argv=None) -> int:
    repo = repo_from_argv(argv)
    docs = documented(repo)
    read = read_by_backend(repo)
    if len(docs) < 3 or len(read) < 3:
        print("check-settings: parsed almost nothing; the patterns have drifted", file=sys.stderr)
        return 1
    inert = sorted(docs - set(read))
    undocumented = sorted(set(read) - docs)
    for name in inert:
        print(f"  {name}: documented in corral.env.example and read by nothing", file=sys.stderr)
    for name in undocumented:
        print(f"  {name}: read in {', '.join(sorted(read[name]))} and not documented in "
              f"corral.env.example", file=sys.stderr)
    if inert or undocumented:
        return 1
    print(f"check-settings: OK ({len(docs)} settings, all documented and all read)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
