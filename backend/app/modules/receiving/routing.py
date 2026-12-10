"""Who confirms a receipt, chosen per project (founder decision R-1, 10 Dec 2026).

The Project Manager of a project (or the Super Admin) chooses one of two ways:

- `department_head`: each receipt (material GRN, service GRN, site purchase) is recorded
  for one of the project's departments, and the head of that department confirms it -
  the prototype's "in-charge of the requisition's department". A department with no head
  falls back to anyone with the confirm right on the project.
- `any_confirmer` (the default): anyone with the confirm right (`receiving.confirm`) on
  the project confirms, as before.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Forbidden, NotAvailable
from app.core.principal import Principal
from app.platform.access.public import SUPER_ADMIN, in_scope, user_roles
from app.platform.audit.public import record
from app.platform.projects.public import department, departments, visible

CONFIRM = "receiving.confirm"
MODES = ("department_head", "any_confirmer")
DEFAULT = "any_confirmer"
PROJECT_MANAGER = "project_manager"


class InvalidRoute(ValueError):
    pass


def mode(db: Session, project_id: uuid.UUID | str) -> str:
    found = db.scalar(
        text(
            "SELECT mode FROM receiving_confirm_routes"
            " WHERE org_id = app_current_org() AND project_id = :p"
        ),
        {"p": project_id},
    )
    return str(found) if found else DEFAULT


def _may_choose(db: Session, actor: Principal, project_id: uuid.UUID) -> bool:
    roles = user_roles(db, actor.user_id)
    if SUPER_ADMIN in roles:
        return True
    return PROJECT_MANAGER in roles and in_scope(db, actor, "project", project_id)


def view(db: Session, actor: Principal, project_id: uuid.UUID) -> dict[str, Any]:
    if not visible(db, actor, project_id):
        raise NotAvailable()
    row = db.execute(
        text(
            "SELECT mode, set_by, set_at FROM receiving_confirm_routes"
            " WHERE org_id = app_current_org() AND project_id = :p"
        ),
        {"p": project_id},
    ).first()
    return {
        "project_id": str(project_id),
        "mode": row.mode if row else DEFAULT,
        "set_by": str(row.set_by) if row else None,
        "set_at": row.set_at if row else None,
        "you_may_change": _may_choose(db, actor, project_id),
        "departments": [
            {
                "id": str(d.id),
                "name": d.name,
                "head_user_id": str(d.head_user_id) if d.head_user_id else None,
            }
            for d in departments(db, project_id)
        ],
    }


def set_mode(db: Session, actor: Principal, project_id: uuid.UUID, new: str) -> dict[str, Any]:
    if not visible(db, actor, project_id):
        raise NotAvailable()
    if new not in MODES:
        raise InvalidRoute(f"mode must be one of {', '.join(MODES)}")
    if not _may_choose(db, actor, project_id):
        raise Forbidden("only the project's Project Manager or the Super Admin can choose this")
    before = mode(db, project_id)
    db.execute(
        text(
            "INSERT INTO receiving_confirm_routes (org_id, project_id, mode, set_by)"
            " VALUES (app_current_org(), :p, :m, :u) ON CONFLICT (org_id, project_id)"
            " DO UPDATE SET mode = :m, set_by = :u, set_at = now()"
        ),
        {"p": project_id, "m": new, "u": actor.user_id},
    )
    record(
        db,
        org_id=actor.org_id,
        action="receiving.confirm_route_set",
        actor_user_id=actor.user_id,
        subject_type="project",
        subject_id=str(project_id),
        data={"from": before, "to": new},
    )
    return view(db, actor, project_id)


def department_for(
    db: Session, project_id: uuid.UUID | str, department_id: uuid.UUID | str | None
) -> uuid.UUID | None:
    """The department a new receipt is recorded for: required when the project routes
    to the department head, and always one of the project's own departments."""
    if department_id is None:
        if mode(db, project_id) == "department_head":
            raise InvalidRoute(
                "choose the department: this project's receipts are confirmed by the"
                " department head"
            )
        return None
    dep = department(db, uuid.UUID(str(department_id)))
    if dep is None or str(dep.project_id) != str(project_id):
        raise InvalidRoute("the department is not one of this project's departments")
    return dep.id


def confirmer(
    db: Session, project_id: uuid.UUID | str, department_id: uuid.UUID | str | None
) -> uuid.UUID | None:
    """The one person who confirms this receipt, or None when anyone with the confirm
    right on the project may."""
    if mode(db, project_id) != "department_head" or department_id is None:
        return None
    dep = department(db, uuid.UUID(str(department_id)))
    return dep.head_user_id if dep and dep.head_user_id else None


def may_confirm(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID | str,
    department_id: uuid.UUID | str | None,
) -> bool:
    head = confirmer(db, project_id, department_id)
    if head is not None:
        return head == actor.user_id
    return CONFIRM in actor.permissions


def check_confirm(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID | str,
    department_id: uuid.UUID | str | None,
) -> None:
    if not may_confirm(db, actor, project_id, department_id):
        if confirmer(db, project_id, department_id) is not None:
            raise Forbidden("on this project the head of the receipt's department confirms it")
        raise Forbidden("you do not have the right for this")


def heads_any(db: Session, actor: Principal) -> bool:
    """Does this person head a department on a project that routes to department heads?"""
    projects = db.scalars(
        text(
            "SELECT project_id FROM receiving_confirm_routes"
            " WHERE org_id = app_current_org() AND mode = 'department_head'"
        )
    ).all()
    return any(d.head_user_id == actor.user_id for p in projects for d in departments(db, p))
