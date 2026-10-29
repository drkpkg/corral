#!/usr/bin/env python3
"""
Every pointer at the specification has to land somewhere.

Lifted from OSaaS (`scripts/checks/check_spec_references.py`), where 17 citations named
roadmap sections that were never written and read exactly like ones that were. A citation is
provenance, and nothing resolved it. Rules, all about resolution and never about content:

1. `docs/...` and `lab/...` paths must exist.
2. `PLAN 1.7` / `PLAN.md 1.7` must be an item of a numbered phase in PLAN.md, and
   `PLAN.md phase 2` must be a phase heading.
3. `ADR 0009` must have a file in docs/adr/. `OSaaS ADR 0009` is another project's and is skipped.
4. `scripts/...` paths must exist, at the root or under backend/.
5. A backticked `` `make <target>` `` must be a Makefile target. Only backticked: unquoted, the
   pattern matches English ("make sure").

Allowed exceptions carry their reason, and an exception that no longer matches anything fails too.

Negative control: tests/test_check_spec_references.py cites `PLAN 9.9`, `ADR 0099`,
`docs/404-nope.md`, a missing script and `make nope`, and expects each one reported.

Run: make check-spec-references
"""

import re
import sys

from _repo import repo_from_argv

ROOTS = ("backend", "cli", "scripts", "docs", "lab", "examples", "packaging", "setup",
         "frontend/src", "frontend/scripts")
FILES = ("Makefile", "CLAUDE.md", "README.md", "PLAN.md", "corral.env.example", "compose.dev.yaml")
SUFFIXES = {".py", ".sh", ".md", ".yaml", ".yml", ".toml", ".ini", ".example", ".service", "",
            ".ts", ".mjs"}
SKIP_PARTS = {"__pycache__", ".venv", ".git", "dist", "htmlcov", ".pytest_cache", ".ruff_cache",
              "node_modules", "generated"}
# This check and its test name the negative control's broken pointers on purpose.
SKIP_FILES = {"scripts/checks/check_spec_references.py",
              "scripts/checks/tests/test_check_spec_references.py"}

PATH_CITATION = re.compile(r"(?<![\w/.-])(?:docs|lab)/(?:[\w.-]+/)*[\w.-]+")
SCRIPT_PATH = re.compile(r"(?<![\w/.-])scripts/(?:[\w.-]+/)*[\w.-]+\.(?:py|sh)")
MAKE_TARGET = re.compile(r"`make ([a-z][\w-]*)[^`]*`")
PLAN_ITEM = re.compile(r"\bPLAN(?:\.md)?\s+(\d+\.\d+)\b")
PLAN_PHASE = re.compile(r"\bPLAN(?:\.md)?\s+phase\s+(\d+)\b")
ADR_NUMBER = re.compile(r"(?<!OSaaS )\bADR[-\s](\d{4})\b")

# (file, cited text, reason). Prose that names something on purpose although it does not resolve.
ALLOWED: tuple = ()


def source_files(repo):
    seen = set()
    for name in FILES:
        path = repo / name
        if path.is_file():
            seen.add(path)
            yield path
    for root in ROOTS:
        base = repo / root
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path in seen or SKIP_PARTS & set(path.parts):
                continue
            if path.suffix not in SUFFIXES:
                continue
            seen.add(path)
            yield path


def plan_numbers(repo):
    """Phase numbers and item numbers: `## 2. Manifests` gives 2; its `3. Plan` gives 2.3."""
    phases, items, phase = set(), set(), None
    for line in (repo / "PLAN.md").read_text(encoding="utf-8").splitlines():
        heading = re.match(r"^##\s+(?:(\d+)\.\s)?", line)
        if heading:
            phase = heading.group(1)
            if phase is not None:
                phases.add(phase)
            continue
        item = re.match(r"^(\d+)\.\s", line)
        if item and phase is not None:
            items.add(f"{phase}.{item.group(1)}")
    return phases, items


def main(argv=None) -> int:
    repo = repo_from_argv(argv)
    phases, items = plan_numbers(repo)
    adrs = {path.name[:4] for path in (repo / "docs" / "adr").glob("[0-9][0-9][0-9][0-9]-*.md")}
    makefile = repo / "Makefile"
    targets = set(re.findall(r"(?m)^([a-zA-Z][\w.-]*):", makefile.read_text())) \
        if makefile.is_file() else set()
    if not items or not adrs or not targets:
        print("check-spec-references: read no plan items, ADRs or make targets; "
              "this check would pass vacuously", file=sys.stderr)
        return 1

    problems, used = [], set()
    for path in source_files(repo):
        relative = path.relative_to(repo).as_posix()
        if relative in SKIP_FILES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            def report(cited: str, why: str, relative=relative, number=number):
                for entry in ALLOWED:
                    if entry[0] == relative and entry[1] in cited:
                        used.add(entry)
                        return
                problems.append(f"{relative}:{number}: `{cited}` {why}")

            for match in PATH_CITATION.finditer(line):
                cited = match.group(0).rstrip(".,;:)]`'\"")
                token_start = line.rfind(" ", 0, match.start()) + 1
                if "://" in line[token_start: match.start()]:
                    continue  # part of a URL: somebody else's docs
                target = repo / cited
                if target.exists() or list(target.parent.glob(target.name + "*")):
                    continue
                report(cited, "does not exist")
            for match in SCRIPT_PATH.finditer(line):
                cited = match.group(0)
                if not ((repo / cited).exists() or (repo / "backend" / cited).exists()):
                    report(cited, "does not exist at the root or under backend/")
            for match in MAKE_TARGET.finditer(line):
                if match.group(1) not in targets:
                    report(f"make {match.group(1)}", "is not a Makefile target")
            for match in PLAN_ITEM.finditer(line):
                if match.group(1) not in items:
                    report(match.group(0), "is not an item of a numbered phase in PLAN.md")
            for match in PLAN_PHASE.finditer(line):
                if match.group(1) not in phases:
                    report(match.group(0), "is not a phase heading in PLAN.md")
            for match in ADR_NUMBER.finditer(line):
                if match.group(1) not in adrs:
                    report(match.group(0), "has no file in docs/adr/")

    for entry in ALLOWED:
        if entry not in used:
            problems.append(f"the exception for `{entry[1]}` in {entry[0]} matches nothing; "
                            f"delete it")
    if problems:
        print("check-spec-references: pointers that do not resolve\n", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    print(f"check-spec-references: OK ({len(items)} plan items, {len(adrs)} ADRs, "
          f"{len(targets)} make targets)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
