"""
Where a request acts. A Scope is made only by IncusClient, which checks what it names exists.

* `client.scope(project, target)`: one project, optionally one member.
* `client.member_scope(member)`: no project, one member, for member-specific cluster objects
  (a pool's `size` and `source`, its resources).
* `client.all_projects(target)`: every project, read-only, for the inventory.

Measured 2026-10-12 (lab/incus-api-probe.py): listing instances in a project that does not
exist returns an empty list with HTTP 200, and asking for an instance there returns "Instance not
found", exactly as if it were absent. An unvalidated project name would make every plan conclude
"missing, create it" (unknown is not zero, ADR 0005).
"""

from dataclasses import dataclass, field

_MINT = object()


@dataclass(frozen=True)
class Scope:
    project: str | None = None
    target: str | None = None
    all_projects: bool = False
    _token: object = field(default=None, repr=False, compare=False)

    def __post_init__(self):
        if self._token is not _MINT:
            raise TypeError("a Scope is made by IncusClient, which validates it")

    @property
    def read_only(self) -> bool:
        return self.all_projects

    def params(self) -> dict:
        params = {}
        if self.all_projects:
            params["all-projects"] = "true"
        elif self.project:
            params["project"] = self.project
        if self.target:
            params["target"] = self.target
        return params
