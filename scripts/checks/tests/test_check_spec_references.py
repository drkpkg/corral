import check_spec_references as check
from conftest import run


def test_the_real_tree_passes(repo):
    assert run(check, repo) == 0


def test_every_kind_of_broken_pointer_is_reported(repo, capsys):
    (repo / "docs" / "broken.md").write_text(
        "See PLAN 9.9 and PLAN.md phase 42, ADR 0099, docs/404-nope.md, lab/nope.sh,\n"
        "scripts/checks/does_not_exist.py and `make nope`.\n"
        "OSaaS ADR 0099 is another project's and is fine.\n"
    )
    assert run(check, repo) == 1
    err = capsys.readouterr().err
    for cited in ("PLAN 9.9", "PLAN.md phase 42", "ADR 0099", "docs/404-nope.md", "lab/nope.sh",
                  "scripts/checks/does_not_exist.py", "make nope"):
        assert f"`{cited}`" in err, cited
    assert err.count("ADR 0099") == 1
