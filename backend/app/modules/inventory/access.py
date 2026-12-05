"""Who may see and act on which store (BR-404, role-permissions.md rule 4).

Store roles act only for their own stores: a Store Manager or Store In-charge sees the
stores they are named on (an access `store` scope, kept in step by `stores.py`). Everyone
else sees the stores of the projects they may see. A store one may not see is 404.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Forbidden, NotAvailable
from app.core.principal import Principal
from app.platform.access.public import SUPER_ADMIN, in_scope, user_roles
from app.platform.projects.public import projects_of, sees_every_project, visible

STORE_ROLES = frozenset({"store_manager", "store_in_charge"})


def store_limited(db: Session, principal: Principal) -> bool:
    roles = user_roles(db, principal.user_id)
    if SUPER_ADMIN in roles or not roles & STORE_ROLES:
        return False
    return not sees_every_project(db, principal)


def can_see(db: Session, principal: Principal, store_id: uuid.UUID, project_id: uuid.UUID) -> bool:
    if store_limited(db, principal):
        return in_scope(db, principal, "store", store_id)
    return visible(db, principal, project_id)


def visible_store_ids(db: Session, principal: Principal) -> set[uuid.UUID] | None:
    """None means every store of the company; otherwise the stores this person may see."""
    limited = store_limited(db, principal)
    if not limited and sees_every_project(db, principal):
        return None
    rows = db.execute(text("SELECT id, project_id FROM inventory_stores")).all()
    if limited:
        return {r.id for r in rows if in_scope(db, principal, "store", r.id)}
    mine = set(projects_of(db, principal.user_id))
    return {r.id for r in rows if r.project_id in mine}


def store_row(db: Session, principal: Principal, store_id: uuid.UUID) -> dict[str, object]:
    row = (
        db.execute(
            text("SELECT id, project_id, name, active FROM inventory_stores WHERE id = :s"),
            {"s": store_id},
        )
        .mappings()
        .first()
    )
    if row is None or not can_see(db, principal, store_id, row["project_id"]):
        raise NotAvailable()
    return dict(row)


def require(principal: Principal, permission: str) -> None:
    if permission not in principal.permissions:
        raise Forbidden("you do not have the right for this")
