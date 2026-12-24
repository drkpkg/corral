"""
Every model, imported in one place so Alembic sees the whole schema.

make check-migrations compares the migration chain, replayed from nothing, with what this module
registers on `db.metadata`. A model that is not imported here is invisible to that check.
"""

from domains.backups.models import (  # noqa: F401
    Backup,
    RecoveryKey,
    Restore,
    ScheduledRun,
    Target,
    Verification,
)
from domains.cluster.models import Cluster, PoolBacking  # noqa: F401
from domains.identity.models import ApiToken, RoleAssignment  # noqa: F401
from domains.instances.models import InstanceAction  # noqa: F401
from domains.operations.models import Operation, OperationStep  # noqa: F401
from domains.stacks.models import (  # noqa: F401
    Plan,
    Stack,
    StackDeletion,
    StackRevision,
    StackSecret,
)
from infrastructure.database import db  # noqa: F401
