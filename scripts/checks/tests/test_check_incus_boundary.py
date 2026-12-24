import check_incus_boundary as check
from conftest import run


def test_the_real_tree_passes(repo):
    assert run(check, repo) == 0


def test_running_a_process_is_reported(repo, capsys):
    (repo / "backend" / "shared" / "shell.py").write_text(
        "import os\nimport subprocess\n\nos.system('incus list')\n"
    )
    assert run(check, repo) == 1
    err = capsys.readouterr().err
    assert "imports subprocess" in err
    assert "calls os.system" in err


def test_an_incus_path_outside_the_client_is_reported(repo, capsys):
    (repo / "backend" / "domains" / "shortcut.py").write_text('URL = "/1.0/instances"\n')
    assert run(check, repo) == 1
    assert "Incus API path '/1.0/instances' outside" in capsys.readouterr().err


def test_an_incus_path_inside_the_client_is_fine(repo):
    client = repo / "backend" / "infrastructure" / "incus"
    client.mkdir(exist_ok=True)
    (client / "client.py").write_text('URL = "/1.0/instances"\n')
    assert run(check, repo) == 0


def test_gssapi_outside_the_kerberos_module_is_reported(repo, capsys):
    (repo / "backend" / "domains" / "shortcut_krb.py").write_text("import gssapi\n")
    assert run(check, repo) == 1
    assert "imports gssapi outside" in capsys.readouterr().err


def test_only_the_backup_engine_may_run_a_process(repo, capsys):
    infrastructure = repo / "backend" / "infrastructure"
    infrastructure.mkdir(exist_ok=True)
    (infrastructure / "restic.py").write_text("import subprocess\n")
    assert run(check, repo) == 0
    (infrastructure / "restic_server.py").write_text("import subprocess\n")
    (infrastructure / "restic.py").write_text("import os\nimport pty\n\nos.system('restic')\n")
    assert run(check, repo) == 1
    err = capsys.readouterr().err
    assert "restic_server.py:1: imports subprocess" in err
    assert "restic.py:2: imports pty" in err and "restic.py:4: calls os.system" in err
