"""Shared by the checks: which repository to check. Tests point it at a broken copy."""

import pathlib
import sys

DEFAULT = pathlib.Path(__file__).resolve().parents[2]


def repo_from_argv(argv=None) -> pathlib.Path:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) >= 2 and argv[0] == "--repo":
        return pathlib.Path(argv[1]).resolve()
    return DEFAULT
