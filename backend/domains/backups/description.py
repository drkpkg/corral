"""
A backup's description (ADR 0020, "What a backup holds"): the stack's name, the manifest of the
revision it was taken at, its secrets and what each volume is. It is the last thing stored, and a
backup without it does not count.

The secrets are encrypted with the recovery key whether or not the target is, because an
unencrypted target is one whose files anybody may read.
"""

import hashlib
import json
from dataclasses import dataclass

from cryptography.fernet import Fernet, InvalidToken

from domains.backups.models import Backup
from domains.backups.port import BackupEngine

DESCRIPTION = "description.json"
FORMAT = 1
# What a restore needs to know of each volume. `idmap` is the volume's `volatile.idmap.last` when
# it was copied, or None: the files in the archive are owned as that map left them. A backup
# taken before step 3 does not have the key at all.
_VOLUME = ("name", "size", "stored", "bytes", "sha256", "idmap")


class Unusable(Exception):
    """The description was read and cannot be used: damaged, or of another backup."""


@dataclass(frozen=True)
class Described:
    backup: str
    stack: dict                     # id, name, project
    revision: int
    manifest: str
    secrets: dict                   # name -> value
    volumes: list[dict]
    digest: str                     # sha256 of the description's bytes

    def volume(self, name: str) -> dict:
        return next(v for v in self.volumes if v["name"] == name)


def secrets_box(recovery_key: str) -> Fernet:
    """The recovery key is 32 bytes in base64url without its padding, which Fernet asks for."""
    return Fernet(recovery_key + "=")


def build(backup: Backup, stack, revision, secrets: dict, recovery_key: str) -> bytes:
    sealed = secrets_box(recovery_key).encrypt(json.dumps(secrets).encode()).decode()
    return json.dumps({
        "format": FORMAT, "backup": backup.id, "created_at": backup.created_at.isoformat(),
        "stack": {"id": stack.id, "name": stack.name, "project": stack.project},
        "revision": revision.number, "manifest": revision.manifest, "secrets": sealed,
        "volumes": [{key: v[key] for key in _VOLUME if key in v} for v in backup.volumes],
    }, indent=1).encode()


def parse(data: bytes, recovery_key: str) -> Described:
    try:
        described = json.loads(data)
        if described["format"] != FORMAT:
            raise Unusable(f"the description has format {described['format']!r}")
        secrets = json.loads(secrets_box(recovery_key).decrypt(described["secrets"].encode()))
        return Described(
            backup=described["backup"], stack=dict(described["stack"]),
            revision=int(described["revision"]), manifest=described["manifest"],
            secrets={str(name): str(value) for name, value in secrets.items()},
            volumes=[dict(v) for v in described["volumes"]],
            digest=hashlib.sha256(data).hexdigest())
    except InvalidToken:
        raise Unusable("its secrets do not open with this recovery key") from None
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise Unusable(f"the description is not usable ({type(error).__name__})") from None


def read(repository: BackupEngine, backup: Backup, recovery_key: str,
         timeout: float) -> Described:
    """Raises EngineError when it could not be read, and Unusable when what was read is not this
    backup's description."""
    with repository.read(backup.description, DESCRIPTION, timeout) as stream:
        data = stream.read()
    # Parsed only once the engine has ended well: what a failed read gave is not a description.
    described = parse(data, recovery_key)
    if not matches(described, backup):
        raise Unusable("the description is of another backup")
    return described


def matches(described: Described, backup: Backup) -> bool:
    def facts(volumes):
        return [(v.get("name"), v.get("stored"), v.get("sha256")) for v in volumes]
    return (described.backup == backup.id and described.stack.get("id") == backup.stack_id
            and facts(described.volumes) == facts(backup.volumes))
