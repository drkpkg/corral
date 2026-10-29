import json

import check_manifest_schema as check
from conftest import run


def _edit(repo, change):
    path = repo / "schema" / "stack.v1.json"
    schema = json.loads(path.read_text())
    change(schema)
    path.write_text(json.dumps(schema))


def test_the_real_tree_passes(repo):
    assert run(check, repo) == 0


def test_a_field_without_a_class_is_reported(repo, capsys):
    def drop(schema):
        del schema["$defs"]["service"]["properties"]["env"]["x-corral-change"]
    _edit(repo, drop)
    assert run(check, repo) == 1
    assert "#/$defs/service/properties/env: x-corral-change is None" in capsys.readouterr().err


def test_an_unknown_class_is_reported(repo, capsys):
    def bad(schema):
        schema["$defs"]["volume"]["properties"]["size"]["x-corral-change"] = "hot"
    _edit(repo, bad)
    assert run(check, repo) == 1
    assert "volume/properties/size: x-corral-change is 'hot'" in capsys.readouterr().err


def test_a_map_entry_without_a_class_is_reported(repo, capsys):
    def drop(schema):
        del schema["properties"]["spec"]["properties"]["volumes"]["additionalProperties"][
            "x-corral-change"]
    _edit(repo, drop)
    assert run(check, repo) == 1
    assert "volumes/additionalProperties" in capsys.readouterr().err


def test_an_example_that_does_not_validate_is_reported(repo, capsys):
    path = repo / "examples" / "stacks" / "shop.yaml"
    path.write_text(path.read_text().replace("name: shop", "name: Shop_1"))
    assert run(check, repo) == 1
    assert "examples/stacks/shop.yaml: metadata/name" in capsys.readouterr().err


def test_an_invalid_schema_is_reported(repo, capsys):
    def bad(schema):
        schema["properties"]["kind"]["type"] = "stringy"
    _edit(repo, bad)
    assert run(check, repo) == 1
    assert "not a valid schema" in capsys.readouterr().err
