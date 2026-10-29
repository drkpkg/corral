"""What the Incus client raises.

Messages carry paths and Incus's error text, never request bodies.
"""


class IncusError(Exception):
    """Incus answered with an error."""

    def __init__(self, status: int, message: str, method: str = "", path: str = ""):
        super().__init__(f"{method} {path}: {status} {message}".strip())
        self.status = status
        self.message = message
        self.method = method
        self.path = path


class NotFound(IncusError):
    """404 inside a validated scope: the object really is absent."""


class PreconditionFailed(IncusError):
    """412: the object changed since it was read (If-Match)."""


class IncusUnreachable(Exception):
    """No member answered, or the answer was lost. What Incus did is unknown, not failed."""


class CertificateMismatch(IncusUnreachable):
    """The member presented a certificate other than the pinned one. Not retried on another
    member: the cluster certificate is the same on all of them, and it changes on
    `cluster enable` (ADR 0010). Trust has to be renewed on purpose."""


class ScopeError(Exception):
    """A project-scoped request without a validated scope, or with project/target smuggled in."""


class OwnershipError(Exception):
    """The object's `user.corral.*` keys do not name the stack being operated on (ADR 0009)."""
