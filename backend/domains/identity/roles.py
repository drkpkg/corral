"""The role map: grant, revoke, look up. There is always at least one admin."""

from domains.identity.models import RoleAssignment
from infrastructure.database import db
from shared.auth import ROLES, is_root
from shared.problem_details import ProblemDetailError


def _check_principal(principal: str) -> str:
    principal = principal.strip()
    if "@" not in principal or principal.startswith("@") or principal.endswith("@"):
        raise ProblemDetailError(422, "Invalid principal", "Expected name@REALM.")
    if is_root(principal):
        raise ProblemDetailError(422, "root cannot have a role", "root never signs in (ADR 0011).")
    return principal


def role_of(principal: str) -> str | None:
    row = db.session.execute(db.select(RoleAssignment).filter_by(principal=principal)
                             ).scalar_one_or_none()
    return row.role if row else None


def _admins_other_than(principal: str) -> int:
    return db.session.execute(db.select(db.func.count()).select_from(RoleAssignment).where(
        RoleAssignment.role == "admin", RoleAssignment.principal != principal)).scalar_one()


def grant(principal: str, role: str, granted_by: str) -> RoleAssignment:
    principal = _check_principal(principal)
    if role not in ROLES:
        raise ProblemDetailError(422, "Unknown role", f"One of: {', '.join(ROLES)}.")
    row = db.session.execute(db.select(RoleAssignment).filter_by(principal=principal)
                             .with_for_update()).scalar_one_or_none()
    if row is not None and row.role == "admin" and role != "admin" \
            and _admins_other_than(principal) == 0:
        raise ProblemDetailError(409, "The last admin", "Grant admin to someone else first.")
    if row is None:
        row = RoleAssignment(principal=principal, role=role, granted_by=granted_by)
        db.session.add(row)
    else:
        row.role, row.granted_by = role, granted_by
    db.session.commit()
    return row


def revoke(principal: str) -> None:
    row = db.session.execute(db.select(RoleAssignment).filter_by(principal=principal)
                             .with_for_update()).scalar_one_or_none()
    if row is None:
        raise ProblemDetailError(404, "No such role assignment")
    if row.role == "admin" and _admins_other_than(principal) == 0:
        raise ProblemDetailError(409, "The last admin", "Grant admin to someone else first.")
    db.session.delete(row)
    db.session.commit()


def listing() -> list[dict]:
    rows = db.session.execute(db.select(RoleAssignment).order_by(RoleAssignment.principal)
                              ).scalars()
    return [{"principal": r.principal, "role": r.role, "granted_by": r.granted_by,
             "granted_at": r.granted_at.isoformat()} for r in rows]
