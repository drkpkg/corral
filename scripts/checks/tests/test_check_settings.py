import check_settings as check
from conftest import run


def test_the_real_tree_passes(repo):
    assert run(check, repo) == 0


def test_documented_but_unread_is_reported(repo, capsys):
    with open(repo / "corral.env.example", "a") as env:
        env.write("CORRAL_TRUSTED_PROXY_COUNT=2\n")
    assert run(check, repo) == 1
    assert "CORRAL_TRUSTED_PROXY_COUNT: documented" in capsys.readouterr().err


def test_read_but_undocumented_is_reported(repo, capsys):
    (repo / "backend" / "shared" / "sneaky.py").write_text(
        'import os\n\nVALUE = os.environ.get("CORRAL_SNEAKY")\n'
    )
    assert run(check, repo) == 1
    assert "CORRAL_SNEAKY: read in backend/shared/sneaky.py" in capsys.readouterr().err


def test_a_docstring_mention_is_not_a_read(repo, capsys):
    (repo / "backend" / "shared" / "prose.py").write_text('"""Mentions CORRAL_GHOST."""\n')
    assert run(check, repo) == 0
