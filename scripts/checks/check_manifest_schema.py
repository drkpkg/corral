#!/usr/bin/env python3
"""
The manifest's JSON Schema is the single source (ADR 0004), and every field has a change class
(ADR 0006).

* `schema/stack.v1.json` is a valid draft 2020-12 schema;
* every value of a `properties` map, and every `additionalProperties` that is a schema, carries
  `x-corral-change` with one of `live`, `restart`, `replace` or `stack`. A field without a class
  would leave phase 3's diff guessing what a change to it does. `if`, `then`, `else` and `not`
  are skipped: they constrain fields declared elsewhere;
* every manifest in `examples/stacks/` validates against it.

Negative control: tests/test_check_manifest_schema.py removes a class, puts in an unknown one,
and breaks an example, and expects each reported.

Run: make check-manifest-schema
"""

import json
import sys

import yaml
from _repo import repo_from_argv
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

CLASSES = {"live", "restart", "replace", "stack"}
# Constraints on fields declared elsewhere, not declarations: their `properties` name no new field.
CONSTRAINTS = {"if", "then", "else", "not", "propertyNames"}
SCHEMA = ("schema", "stack.v1.json")


def unclassified(node, path="#") -> list[str]:
    """Pointers to fields without a valid x-corral-change."""
    problems = []
    if isinstance(node, dict):
        for name, child in (node.get("properties") or {}).items():
            where = f"{path}/properties/{name}"
            found = child.get("x-corral-change") if isinstance(child, dict) else None
            if found not in CLASSES:
                problems.append(f"{where}: x-corral-change is {found!r}")
        extra = node.get("additionalProperties")
        if isinstance(extra, dict) and extra.get("x-corral-change") not in CLASSES:
            problems.append(f"{path}/additionalProperties: x-corral-change is "
                            f"{extra.get('x-corral-change')!r}")
        for key, child in node.items():
            if key == "properties" and isinstance(child, dict):
                for name, grandchild in child.items():
                    problems += unclassified(grandchild, f"{path}/properties/{name}")
            elif key not in CONSTRAINTS and isinstance(child, (dict, list)):
                problems += unclassified(child, f"{path}/{key}")
    elif isinstance(node, list):
        for index, child in enumerate(node):
            problems += unclassified(child, f"{path}/{index}")
    return problems


def main(argv=None) -> int:
    repo = repo_from_argv(argv)
    path = repo.joinpath(*SCHEMA)
    problems = []
    try:
        schema = json.loads(path.read_text())
        Draft202012Validator.check_schema(schema)
    except (OSError, ValueError) as error:
        print(f"check-manifest-schema: cannot read {'/'.join(SCHEMA)}: {error}", file=sys.stderr)
        return 1
    except SchemaError as error:
        print(f"check-manifest-schema: {'/'.join(SCHEMA)} is not a valid schema: "
              f"{error.message}", file=sys.stderr)
        return 1
    problems += [f"{'/'.join(SCHEMA)} {p}" for p in unclassified(schema)]

    validator = Draft202012Validator(schema)
    examples = sorted((repo / "examples" / "stacks").glob("*.yaml"))
    if not examples:
        problems.append("examples/stacks/ holds no manifest to validate")
    for example in examples:
        document = yaml.safe_load(example.read_text())
        for error in validator.iter_errors(document):
            where = "/".join(str(p) for p in error.absolute_path) or "(root)"
            problems.append(f"{example.relative_to(repo).as_posix()}: {where}: {error.message}")

    if problems:
        print("check-manifest-schema: the schema is the single source, and every field has a "
              "change class (ADR 0004, ADR 0006)\n", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    print(f"check-manifest-schema: OK ({len(examples)} examples)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
