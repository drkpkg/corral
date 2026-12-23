"""
Backup targets and the recovery key (ADR 0020, step 1).

A target is tested before it is stored or changed, so a stored one worked at least once.
"""

import json
import re
import secrets
import uuid
from datetime import UTC, datetime

from sqlalchemy.dialects.postgresql import insert

from domains.backups import declared
from domains.backups.models import Backup, RecoveryKey, Restore, Target
from domains.backups.port import BackupTarget, Field, MissingFile, TargetError, clean_path
from domains.operations.models import OPEN, Operation
from infrastructure import targets as kinds
from infrastructure.database import db
from shared.encryption import decrypt, encrypt
from shared.problem_details import ProblemDetailError

_NAME = re.compile(r"[a-z][a-z0-9-]{0,29}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_TYPES = {"text": str, "pem": str, "number": int, "boolean": bool}


def _invalid(detail: str) -> ProblemDetailError:
    return ProblemDetailError(422, "Invalid backup target", detail)


def _setting(field: Field, value):
    if value is None or value == "":
        value = field.default
    if value is None:
        if field.required:
            raise _invalid(f"{field.name} is required")
        return None
    expected = _TYPES[field.type]
    if not isinstance(value, expected) or (expected is int and isinstance(value, bool)):
        raise _invalid(f"{field.name}: expected a {field.type}")
    # A line break would end an FTP command and start another.
    if field.type == "text" and _CONTROL.search(value):
        raise _invalid(f"{field.name}: control characters are not allowed")
    if field.type == "number" and not 1 <= value <= 65535:
        raise _invalid(f"{field.name}: expected 1 to 65535")
    return value


def _settings(kind: str, given) -> dict:
    if not isinstance(given, dict):
        raise _invalid("settings: expected an object")
    fields = kinds.fields(kind)
    unknown = sorted(set(given) - {f.name for f in fields})
    if unknown:
        raise _invalid(f"unknown settings for {kind}: {', '.join(unknown)}")
    return {f.name: _setting(f, given.get(f.name)) for f in fields}


def check(target: BackupTarget) -> None:
    """Everything a backup, a restore and a prune ask of a target, on one small file."""
    directory = f"corral-check/{uuid.uuid4().hex}"
    path, data = f"{directory}/file", secrets.token_bytes(4096)
    target.put(path, data)
    try:
        if target.size(path) != len(data):
            raise TargetError("the file written has another size")
        if target.get(path) != data or target.get(path, 1000, 500) != data[1000:1500]:
            raise TargetError("the file read back differs from the one written")
        if [(e.path, e.size) for e in target.list(directory)] != [(path, len(data))]:
            raise TargetError("the file written is not in the listing")
    finally:
        target.delete(path)
    try:
        target.size(path)
    except MissingFile:
        return
    raise TargetError("the file is still there after deleting it")


def _check(kind: str, settings: dict, prefix: str) -> str | None:
    try:
        target = kinds.open_target(kind, settings, prefix)
        try:
            check(target)
        finally:
            target.close()
    except TargetError as error:
        return str(error)
    return None


def _require_working(kind: str, settings: dict, prefix: str) -> None:
    error = _check(kind, settings, prefix)
    if error:
        raise ProblemDetailError(422, "The target did not pass its test", error)


def stored_settings(target: Target) -> dict:
    return json.loads(decrypt(target.settings_encrypted))


def secret_fields(kind: str) -> list[str]:
    return [f.name for f in kinds.fields(kind) if f.secret]


def credentials(target: Target) -> list[str]:
    """The values that no error or detail may show."""
    settings = stored_settings(target)
    return [str(settings[name]) for name in secret_fields(target.kind) if settings.get(name)]


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def describe(target: Target, users: dict[str, list[str]] | None = None) -> dict:
    """`users`: what `declared.users()` answers, when many targets are described."""
    settings = stored_settings(target)
    fields = kinds.fields(target.kind)
    return {
        "name": target.name, "kind": target.kind, "prefix": target.prefix,
        "encrypted": target.encrypted,
        "settings": {f.name: settings.get(f.name) for f in fields if not f.secret},
        "secrets_set": [f.name for f in fields if f.secret and settings.get(f.name)],
        "insecure": kinds.insecure(target.kind, settings),
        "checked_at": _iso(target.checked_at), "check_error": target.check_error,
        "created_by": target.created_by, "created_at": _iso(target.created_at),
        "used_by": (declared.users() if users is None else users).get(target.name, []),
    }


def overview() -> dict:
    targets = db.session.execute(db.select(Target).order_by(Target.name)).scalars()
    key = db.session.execute(db.select(RecoveryKey)).scalar_one_or_none()
    users = declared.users()
    return {
        "targets": [describe(t, users) for t in targets],
        "kinds": [{"kind": kind, "fields": [
            {"name": f.name, "type": f.type, "required": f.required, "secret": f.secret,
             "default": f.default} for f in kinds.fields(kind)]} for kind in kinds.KINDS],
        "recovery_key": {"exists": key is not None,
                         "downloaded_at": _iso(key.downloaded_at) if key else None,
                         "downloaded_by": key.downloaded_by if key else None},
    }


def find(name: str) -> Target:
    target = db.session.execute(
        db.select(Target).filter_by(name=name)).scalar_one_or_none()
    if target is None:
        raise ProblemDetailError(404, "No such backup target", name)
    return target


def create(*, name, kind, prefix, encrypted, settings, principal: str) -> dict:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise _invalid("name: lowercase letters, digits and '-', at most 30, "
                       "starting with a letter")
    if not isinstance(kind, str) or kind not in kinds.KINDS:
        raise _invalid(f"kind: expected one of {', '.join(kinds.KINDS)}")
    if not isinstance(encrypted, bool):
        raise _invalid("encrypted: expected true or false")
    try:
        if not isinstance(prefix, str) or len(prefix) > 200:
            raise ValueError
        clean_path(prefix)
    except ValueError:
        raise _invalid("prefix: folders of letters, digits, '.', '_' and '-', separated by '/', "
                       "at most 200 characters") from None
    settings = _settings(kind, settings)
    if db.session.execute(db.select(Target.id).filter_by(name=name)).first():
        raise ProblemDetailError(409, "That backup target already exists", name)
    _require_working(kind, settings, prefix)
    db.session.execute(insert(RecoveryKey).values(
        singleton=True, key_encrypted=encrypt(secrets.token_urlsafe(32)),
    ).on_conflict_do_nothing(index_elements=["singleton"]))
    target = Target(name=name, kind=kind, prefix=prefix, encrypted=encrypted,
                    settings_encrypted=encrypt(json.dumps(settings)),
                    checked_at=datetime.now(UTC), created_by=principal)
    db.session.add(target)
    db.session.commit()
    return describe(target)


def update(name: str, given) -> dict:
    """New settings for the same place. A secret that is left out keeps its value."""
    target = find(name)
    if not isinstance(given, dict):
        raise _invalid("settings: expected an object")
    stored = stored_settings(target)
    kept = {f.name: stored.get(f.name) for f in kinds.fields(target.kind)
            if f.secret and not given.get(f.name)}
    settings = _settings(target.kind, {**given, **kept})
    _require_working(target.kind, settings, target.prefix)
    target.settings_encrypted = encrypt(json.dumps(settings))
    target.checked_at, target.check_error = datetime.now(UTC), None
    db.session.commit()
    return describe(target)


def recheck(name: str) -> dict:
    target = find(name)
    target.check_error = _check(target.kind, stored_settings(target), target.prefix)
    target.checked_at = datetime.now(UTC)
    db.session.commit()
    return describe(target)


def delete(name: str) -> None:
    """corral forgets the target and its backups. The files on it stay."""
    target = find(name)
    busy = db.session.execute(db.select(Operation.id).join(
        Backup, Backup.id == Operation.backup_id).filter(
        Backup.target_id == target.id, Operation.status.in_(OPEN)).limit(1)).scalar_one_or_none()
    if busy is None:
        # A restore reads one of its backups, and its operations name the restore.
        busy = db.session.execute(
            db.select(Operation.id).join(Restore, Restore.id == Operation.restore_id)
            .join(Backup, Backup.id == Restore.backup_id).filter(
                Backup.target_id == target.id, Operation.status.in_(OPEN))
            .limit(1)).scalar_one_or_none()
    if busy is None:
        # A prune names no backup: it works on every target its stack has backups on.
        busy = db.session.execute(db.select(Operation.id).filter(
            Operation.kind == "backup-prune", Operation.status.in_(OPEN), Operation.stack_id.in_(
                db.select(Backup.stack_id).filter_by(target_id=target.id)))
            .limit(1)).scalar_one_or_none()
    if busy is not None:
        raise ProblemDetailError(409, "The target is in use",
                                 f"Operation {busy} is using it. Wait until it ends.",
                                 operation=busy)
    db.session.execute(db.delete(Backup).filter_by(target_id=target.id))
    db.session.delete(target)
    db.session.commit()


def download_recovery_key(principal: str) -> str:
    key = db.session.execute(db.select(RecoveryKey)).scalar_one_or_none()
    if key is None:
        raise ProblemDetailError(404, "No recovery key", "It is made with the first target.")
    value = decrypt(key.key_encrypted)
    key.downloaded_at, key.downloaded_by = datetime.now(UTC), principal
    db.session.commit()
    return value
