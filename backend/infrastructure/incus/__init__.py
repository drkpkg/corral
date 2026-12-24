"""corral's Incus client (ADR 0002). Nothing outside this package talks to Incus."""

from infrastructure.incus.client import (
    IncusClient,
    PortStream,
    Resource,
    disk_usage,
    global_addresses,
    probe_server_certificate,
    users,
)
from infrastructure.incus.errors import (
    CertificateMismatch,
    IncusError,
    IncusUnreachable,
    NotFound,
    OwnershipError,
    PreconditionFailed,
    ScopeError,
)
from infrastructure.incus.operations import Operation, OperationResult, Outcome
from infrastructure.incus.ownership import UNMANAGED, Owner, Unmanaged
from infrastructure.incus.scope import Scope

__all__ = [
    "CertificateMismatch",
    "IncusClient",
    "IncusError",
    "IncusUnreachable",
    "NotFound",
    "Operation",
    "OperationResult",
    "Outcome",
    "Owner",
    "UNMANAGED",
    "Unmanaged",
    "OwnershipError",
    "PortStream",
    "PreconditionFailed",
    "disk_usage",
    "global_addresses",
    "users",
    "probe_server_certificate",
    "Resource",
    "Scope",
    "ScopeError",
]
