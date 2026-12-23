"""
Reading a manifest (ADR 0004): YAML, then the JSON Schema (`schema/stack.v1.json`, the single
source), then the defaults the schema states, then what the schema cannot say: references,
expressions, names that collide inside the stack, and the parts that are not built yet.

Every problem names where it is, as a dotted path, so the CLI and the panel can point at it.
"""

import copy
import hashlib
import json
import pathlib
from dataclasses import asdict, dataclass
from functools import lru_cache

import yaml
from jsonschema import Draft202012Validator

from domains.stacks import interpolation, names
from shared import cron

SCHEMA_PATH = pathlib.Path(__file__).resolve().parents[3] / "schema" / "stack.v1.json"
MAX_BYTES = 1024 * 1024


@dataclass(frozen=True)
class Problem:
    path: str
    message: str

    def to_dict(self) -> dict:
        return asdict(self)


class ManifestError(ValueError):
    def __init__(self, problems: list[Problem]):
        super().__init__("; ".join(f"{p.path}: {p.message}" for p in problems))
        self.problems = problems


@lru_cache(maxsize=1)
def schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text())


@lru_cache(maxsize=1)
def _validator() -> Draft202012Validator:
    return Draft202012Validator(schema())


class _Loader(yaml.SafeLoader):
    """PyYAML keeps the last of two equal keys without a word. A manifest with `env:` written
    twice would lose half of it, so a repeated key is an error."""


def _mapping(loader, node, deep=False):
    seen = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise yaml.constructor.ConstructorError(
                None, None, f"the key {key!r} appears twice", key_node.start_mark)
        seen.add(key)
    return yaml.SafeLoader.construct_mapping(loader, node, deep=deep)


_Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def load(text: str) -> dict:
    if len(text.encode()) > MAX_BYTES:
        raise ManifestError([Problem("(root)", f"a manifest is at most {MAX_BYTES} bytes")])
    try:
        document = yaml.load(text, Loader=_Loader)   # noqa: S506 - a SafeLoader subclass
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        where = f"line {mark.line + 1}" if mark else "(root)"
        problem = getattr(error, "problem", None) or str(error)
        raise ManifestError([Problem(where, f"not valid YAML: {problem}")]) from None
    if not isinstance(document, dict):
        raise ManifestError([Problem("(root)", "a manifest is a YAML mapping")])
    return document


def _dotted(parts) -> str:
    return ".".join(str(p) for p in parts) or "(root)"


def schema_problems(document: dict) -> list[Problem]:
    problems = []
    for error in sorted(_validator().iter_errors(document), key=lambda e: list(e.absolute_path)):
        # A oneOf failure explains itself badly; name the branch that came closest.
        best = error
        if error.context:
            best = min(error.context, key=lambda e: (len(e.context or []), -len(e.path)))
        message = best.message
        if best.validator == "pattern" and isinstance(best.schema, dict):
            described = best.schema.get("description") or _resolve(best.schema).get("description")
            if described:
                message = f"{best.instance!r} is not valid: {described}"
        problems.append(Problem(_dotted(best.absolute_path), message))
    return problems


def _resolve(node: dict) -> dict:
    root = schema()
    while "$ref" in node:
        target = root
        for part in node["$ref"].removeprefix("#/").split("/"):
            target = target[part]
        node = {**target, **{k: v for k, v in node.items() if k != "$ref"}}
    return node


def _with_defaults(node: dict, value):
    """Fill the defaults the schema states into `value` (a copy)."""
    node = _resolve(node)
    if isinstance(value, dict):
        for branch in node.get("oneOf", []):
            if _branch_matches(branch, value):
                value = _with_defaults(branch, value)
        for name, child in (node.get("properties") or {}).items():
            if name in value:
                value[name] = _with_defaults(child, value[name])
            elif "default" in _resolve(child):
                value[name] = copy.deepcopy(_resolve(child)["default"])
        extra = node.get("additionalProperties")
        if isinstance(extra, dict):
            for name in list(value):
                if name not in (node.get("properties") or {}):
                    value[name] = _with_defaults(extra, value[name])
    elif isinstance(value, list) and isinstance(node.get("items"), dict):
        value = [_with_defaults(node["items"], item) for item in value]
    return value


def _branch_matches(branch: dict, value: dict) -> bool:
    """A oneOf branch whose required keys are all present (the manifest already validated, so
    exactly one branch matches)."""
    return all(key in value for key in branch.get("required", []))


def normalize(document: dict) -> dict:
    """The document with every default the schema states written in. Only for a document that
    passed the schema."""
    return _with_defaults(schema(), copy.deepcopy(document))


def digest(normalized: dict) -> str:
    canonical = json.dumps(normalized, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def built(normalized: dict) -> dict:
    """The manifest without what nothing in Incus is made from. An instance made from a revision
    that differs only in the rest is still what the newer one asks for."""
    kept = copy.deepcopy(normalized)
    kept["metadata"].pop("description", None)
    kept["spec"].pop("backups", None)
    for volume in (kept["spec"].get("volumes") or {}).values():
        volume.pop("backup", None)
    return kept


def _interpolated_fields(service_name: str, service: dict):
    """(path, text, secrets allowed) for every string where `${...}` means something."""
    base = f"spec.services.{service_name}"
    for key, value in (service.get("env") or {}).items():
        if isinstance(value, str):
            yield f"{base}.env.{key}", value, True
    for index, item in enumerate(service.get("files") or []):
        yield f"{base}.files.{index}.content", item["content"], True
    for index, route in enumerate(service.get("routes") or []):
        yield f"{base}.routes.{index}.host", route["host"], False
    for kind, probe in (service.get("probes") or {}).items():
        for index, argument in enumerate(probe.get("exec") or []):
            yield f"{base}.probes.{kind}.exec.{index}", argument, False
    incus = service.get("incus") or {}
    for key, value in (incus.get("config") or {}).items():
        yield f"{base}.incus.config.{key}", value, False
    for device, options in (incus.get("devices") or {}).items():
        for key, value in options.items():
            yield f"{base}.incus.devices.{device}.{key}", value, False


def _backup_problems(spec: dict) -> list[Problem]:
    backups = spec.get("backups")
    if backups is None:
        return []
    base, verify = "spec.backups", backups["verify"]
    problems = []
    for path, expression in ((f"{base}.schedule", backups["schedule"]),
                             (f"{base}.verify.schedule", verify["schedule"])):
        why = cron.problem(expression)
        if why:
            problems.append(Problem(path, f"{expression!r} is not a schedule: {why}"))
    if not any(v.get("backup") for v in (spec.get("volumes") or {}).values()):
        problems.append(Problem(base, "no volume has `backup: true`, so there is nothing to "
                                      "back up"))
    for index, command in enumerate(backups.get("pre") or []):
        if command["service"] not in spec["services"]:
            problems.append(Problem(f"{base}.pre.{index}.service",
                                    f"no service {command['service']!r} is declared"))
    if verify.get("restore"):
        problems.append(Problem(f"{base}.verify.restore", "verifying a backup by restoring it "
                                "comes with ADR 0020, step 5; without it, corral reads the "
                                "newest backup back"))
    if "beforeDelete" in verify:
        problems.append(Problem(f"{base}.verify.beforeDelete", "the backup before a delete "
                                "comes with ADR 0020, step 5"))
    return problems


def semantic_problems(manifest: dict) -> list[Problem]:
    """What the schema cannot say. `manifest` is normalized."""
    spec = manifest["spec"]
    problems = _backup_problems(spec)
    secrets = set(spec.get("secrets") or {})
    volumes = set(spec.get("volumes") or {})
    services = spec["services"]

    for name, service in services.items():
        base = f"spec.services.{name}"
        if service.get("egress"):
            problems.append(Problem(f"{base}.egress", "egress rules are not built yet"))
        for key, value in (service.get("env") or {}).items():
            if isinstance(value, dict) and value["secret"] not in secrets:
                problems.append(Problem(f"{base}.env.{key}",
                                        f"no secret {value['secret']!r} is declared"))
        seen_paths = set()
        for index, mount in enumerate(service.get("mounts") or []):
            if mount["volume"] not in volumes:
                problems.append(Problem(f"{base}.mounts.{index}.volume",
                                        f"no volume {mount['volume']!r} is declared"))
            if mount["path"] in seen_paths:
                problems.append(Problem(f"{base}.mounts.{index}.path",
                                        f"{mount['path']} is mounted twice"))
            seen_paths.add(mount["path"])
        seen_files = set()
        for index, item in enumerate(service.get("files") or []):
            if item["path"] in seen_files:
                problems.append(Problem(f"{base}.files.{index}.path",
                                        f"{item['path']} is written twice"))
            seen_files.add(item["path"])
        for path, text, secrets_allowed in _interpolated_fields(name, service):
            for message in interpolation.check(text, secrets_allowed=secrets_allowed,
                                               secrets=secrets, services=set(services)):
                problems.append(Problem(path, message))

    stack = manifest["metadata"]["name"]
    every = []
    for volume in volumes:
        every.append((names.VOLUME, names.volume_name(stack, volume)))
    for name, service in services.items():
        slots = ("a", "b") if service.get("update") == "blue-green" else (None,)
        every += [(names.INSTANCE, names.instance_name(stack, name, s)) for s in slots]
    for kind, name in sorted(set(every)):
        if every.count((kind, name)) > 1:
            problems.append(Problem("spec.services", f"two parts of the stack derive the "
                                    f"{kind} name {name}"))
    return problems


def validate(text: str) -> tuple[dict | None, list[Problem]]:
    """(normalized manifest, []) or (None, problems)."""
    try:
        document = load(text)
    except ManifestError as error:
        return None, error.problems
    problems = schema_problems(document)
    if problems:
        return None, problems
    normalized = normalize(document)
    problems = semantic_problems(normalized)
    return (None, problems) if problems else (normalized, [])
