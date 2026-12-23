"""The kinds of backup target (ADR 0020). A new kind is a module here and a line in KINDS."""

from domains.backups.port import BackupTarget, Field
from infrastructure.targets import ftp, s3

KINDS = {"s3": s3.S3Target, "ftps": ftp.FtpsTarget, "ftp": ftp.FtpTarget}


def fields(kind: str) -> tuple[Field, ...]:
    return KINDS[kind].FIELDS


def insecure(kind: str, settings: dict) -> bool:
    """Whether what is sent to the target, credentials included, can be read on the network."""
    return KINDS[kind].insecure(settings)


def open_target(kind: str, settings: dict, prefix: str) -> BackupTarget:
    return KINDS[kind](settings, prefix)
