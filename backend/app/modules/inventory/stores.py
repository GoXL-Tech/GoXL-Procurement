"""Stores and sites (prototype "Department Views - Stores"; ownership register O-6).

A store belongs to a project and has a kind (the prototype's list for the project's
business model), a Store Manager and a separate Store In-charge who only receives material.
Naming a person gives them an access `store` scope for that store, which is what limits a
store role to its own stores (BR-404); replacing them takes the scope back.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.principal import Principal
from app.modules.inventory import access
from app.platform.access.public import grant_scope, revoke_scope, user_active, user_roles
from app.platform.audit.public import record
from app.platform.projects.public import get as get_project

# The prototype's store kinds (KBM / KINDS), by the project's business model.
KINDS_BY_MODEL: dict[str, tuple[str, ...]] = {
    "epc": (
        "Site store",
        "Yard / laydown",
        "Fabrication shop store",
        "Site office",
        "Service desk",
    ),
    "civil_infrastructure": ("Site store", "Yard / laydown", "Site office", "Service desk"),
    "manufacturing_capex": (
        "Raw material store",
        "Spares & consumables store",
        "Finished goods store",
        "Tool crib",
        "Service desk",
    ),
    "other": ("Site store", "Site office", "Service desk"),
}
ALL_KINDS = (
    "Site store",
    "Yard / laydown",
    "Fabrication shop store",
    "Raw material store",
    "Spares & consumables store",
    "Finished goods store",
    "Tool crib",
    "Site office",
    "Service desk",
)
ROLE_FOR = {"manager_user_id": "store_manager", "in_charge_user_id": "store_in_charge"}
FIELDS = (
    "id, project_id, name, kind, manager_user_id, in_charge_user_id, active, created_at, updated_at"
)


def kinds_for(business_model: str) -> list[str]:
    return list(KINDS_BY_MODEL.get(business_model, KINDS_BY_MODEL["other"]))


def _person(db: Session, user_id: uuid.UUID | None, field: str) -> None:
    if user_id is None:
        return
    if not user_active(db, user_id):
        raise Conflict("that person is not an active user of this company")
    role = ROLE_FOR[field]
    if role not in user_roles(db, user_id):
        label = "Store Manager" if role == "store_manager" else "Store In-charge"
        raise Conflict(f"the person named must have the {label} role")


def _view(db: Session, row: Any) -> dict[str, Any]:
    project = get_project(db, row["project_id"])
    return {
        **dict(row),
        "project_code": project.code if project else None,
        "project_name": project.name if project else None,
    }


def list_stores(
    db: Session, principal: Principal, *, project_id: uuid.UUID | None = None
) -> list[dict[str, Any]]:
    allowed = access.visible_store_ids(db, principal)
    sql = f"SELECT {FIELDS} FROM inventory_stores"  # noqa: S608 - fixed column list
    params: dict[str, Any] = {}
    if project_id is not None:
        sql += " WHERE project_id = :p"
        params["p"] = project_id
    rows = db.execute(text(sql + " ORDER BY name"), params).mappings().all()
    return [_view(db, r) for r in rows if allowed is None or r["id"] in allowed]


def get_store(db: Session, principal: Principal, store_id: uuid.UUID) -> dict[str, Any]:
    access.store_row(db, principal, store_id)
    row = (
        db.execute(
            text(f"SELECT {FIELDS} FROM inventory_stores WHERE id = :s"),  # noqa: S608
            {"s": store_id},
        )
        .mappings()
        .one()
    )
    return _view(db, row)


def create_store(
    db: Session,
    actor: Principal,
    *,
    project_id: uuid.UUID,
    name: str,
    kind: str,
    manager_user_id: uuid.UUID | None = None,
    in_charge_user_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    project = get_project(db, project_id)
    if project is None:
        raise NotAvailable()
    if project.status == "closed":
        raise Conflict("the project is closed")
    name = name.strip()
    if not name:
        raise Conflict("give the store a name")
    if kind not in ALL_KINDS:
        raise Conflict(f"kind must be one of {list(ALL_KINDS)}")
    _person(db, manager_user_id, "manager_user_id")
    _person(db, in_charge_user_id, "in_charge_user_id")
    if db.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM inventory_stores"
            " WHERE project_id = :p AND lower(name) = lower(:n))"
        ),
        {"p": project_id, "n": name},
    ):
        raise Conflict("this project already has a store with that name")
    store_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO inventory_stores (id, org_id, project_id, name, kind, manager_user_id,"
            " in_charge_user_id, created_by) VALUES (:id, :o, :p, :n, :k, :m, :i, :u)"
        ),
        {
            "id": store_id,
            "o": actor.org_id,
            "p": project_id,
            "n": name[:120],
            "k": kind,
            "m": manager_user_id,
            "i": in_charge_user_id,
            "u": actor.user_id,
        },
    )
    for person in {manager_user_id, in_charge_user_id} - {None}:
        assert person is not None
        grant_scope(db, actor, user_id=person, scope_type="store", scope_id=store_id)
    record(
        db,
        org_id=actor.org_id,
        action="inventory.store_added",
        actor_user_id=actor.user_id,
        subject_type="store",
        subject_id=str(store_id),
        data={"project": project.code, "name": name, "kind": kind},
    )
    return get_store(db, actor, store_id)


# BR-007: a site with bulk allocations or call-offs cannot be removed. Bulk Orders is a
# separate optional module, so `app.main.wire_bulk_orders` registers the check; it answers
# why the site is in use, or None.
SiteGuard = Callable[[Session, uuid.UUID, uuid.UUID], str | None]
_site_guard: SiteGuard | None = None


def register_site_guard(guard: SiteGuard | None) -> None:
    global _site_guard
    _site_guard = guard


def update_store(
    db: Session, actor: Principal, store_id: uuid.UUID, changes: dict[str, Any]
) -> dict[str, Any]:
    current = get_store(db, actor, store_id)
    if changes.get("active") is False and current["active"] and _site_guard is not None:
        reason = _site_guard(db, actor.org_id, store_id)
        if reason:
            raise Conflict(reason)
    if "name" in changes:
        name = (changes["name"] or "").strip()
        if not name:
            raise Conflict("give the store a name")
        if db.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM inventory_stores WHERE project_id = :p"
                " AND lower(name) = lower(:n) AND id <> :s)"
            ),
            {"p": current["project_id"], "n": name, "s": store_id},
        ):
            raise Conflict("this project already has a store with that name")
        changes["name"] = name[:120]
    if "kind" in changes and changes["kind"] not in ALL_KINDS:
        raise Conflict(f"kind must be one of {list(ALL_KINDS)}")
    if changes.get("active") is None:
        changes.pop("active", None)
    for field in ROLE_FOR:
        if field in changes:
            _person(db, changes[field], field)
    if not changes:
        return current
    sets = ", ".join(f"{k} = :{k}" for k in changes)
    db.execute(
        text(f"UPDATE inventory_stores SET {sets}, updated_at = now() WHERE id = :s"),  # noqa: S608
        {**changes, "s": store_id},
    )
    after = get_store(db, actor, store_id)
    people_before = {current["manager_user_id"], current["in_charge_user_id"]} - {None}
    people_after = {after["manager_user_id"], after["in_charge_user_id"]} - {None}
    for gone in people_before - people_after:
        assert gone is not None
        revoke_scope(db, actor, user_id=gone, scope_type="store", scope_id=store_id)
    for new in people_after - people_before:
        assert new is not None
        grant_scope(db, actor, user_id=new, scope_type="store", scope_id=store_id)
    record(
        db,
        org_id=actor.org_id,
        action="inventory.store_changed",
        actor_user_id=actor.user_id,
        subject_type="store",
        subject_id=str(store_id),
        data={k: str(v) if isinstance(v, uuid.UUID) else v for k, v in changes.items()},
    )
    return after
