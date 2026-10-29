import check_tracked_sources as check
from conftest import run


def test_the_real_tree_passes(repo):
    assert run(check, repo) == 0


def test_a_source_file_hidden_by_a_bare_pattern_is_reported(repo, capsys):
    (repo / "backend" / "domains" / "instance").mkdir()
    (repo / "backend" / "domains" / "instance" / "models.py").write_text("")
    with open(repo / ".gitignore", "a") as gitignore:
        gitignore.write("instance/\n")
    assert run(check, repo) == 1
    assert "ignored by .gitignore: backend/domains/instance/models.py" in capsys.readouterr().err


def test_an_untracked_source_file_is_reported(repo, capsys):
    (repo / "backend" / "shared" / "new.py").write_text("")
    assert run(check, repo) == 1
    assert "untracked (git add it): backend/shared/new.py" in capsys.readouterr().err
