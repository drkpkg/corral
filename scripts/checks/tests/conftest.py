import pathlib
import shutil
import subprocess
import sys

import pytest

CHECKS = pathlib.Path(__file__).resolve().parents[1]
REPO = CHECKS.parents[1]
sys.path.insert(0, str(CHECKS))


@pytest.fixture
def repo(tmp_path):
    """A copy of the tracked tree (no venvs), committed in a fresh git repo, to break on purpose."""
    files = subprocess.run(["git", "-C", str(REPO), "ls-files", "--cached", "--others",
                            "--exclude-standard"], check=True, capture_output=True,
                           text=True).stdout.split()
    for name in files:
        source = REPO / name
        if source.is_file():
            target = tmp_path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    git = ["git", "-C", str(tmp_path), "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "copy"], check=True)
    return tmp_path


def run(check, repo):
    return check.main(["--repo", str(repo)])
