"""Projects, their departments and their teams.

Visibility follows the founder's rule for Project Teams — "each person then sees only
their assigned projects" (JM p.17-18). Two things decide it:

- `projects.view_all` sees every project of the company (CEO, procurement, finance);
- everyone else sees the projects they are assigned to, which is the same set the
  approval engine reads through `access.in_scope`, because assigning a member also
  grants that person the `project` scope. One assignment, one truth.

Department CAPEX shares are basis points and the whole set of a project is written at
once, so "must total 100%" is checked on a complete picture and never half-applied.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import Conflict, Forbidden, NotAvailable
from app.core.events import publish
from app.core.principal import Principal
from app.platform.access.public import (
    SUPER_ADMIN,
    buyer_role_codes,
    grant_scope,
    revoke_scope,
    user_roles,
)
from app.platform.audit.public import record
from app.platform.identity.public import user_status

MODULE = "projects"
BUSINESS_MODELS = ("epc", "civil_infrastructure", "manufacturing_capex", "other")
STATUSES = ("draft", "active", "on_hold", "closed")
FULL_SHARE_BP = 10_000
VIEW_ALL = "projects.view_all"


@dataclass(frozen=True)
class ProjectInfo:
    id: uuid.UUID
    code: str
    name: str
    business_model: str
    status: str
    client: str | None
    contract_value_paise: int | None
    duration_months: int | None
    start_date: date | None
    state: str | None
    location: str | None


@dataclass(frozen=True)
class DepartmentInfo:
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    head_user_id: uuid.UUID | None
    capex_share_bp: int


def _require_colleague(db: Session, user_id: uuid.UUID) -> None:
    """A person must be an active user of *this* company.

    `access.user_active` answers globally (it is SECURITY DEFINER, for a pre-authentication
    check), so it would happily accept someone from another company. `identity.user_status`
    is read under RLS: a user of another organisation is simply not there, and is reported
    as 404 exactly as access does, so one company cannot probe another's user ids.
    """
    status = user_status(db, user_id)
    if status is None:
        raise NotAvailable()
    if status != "active":
        raise Conflict("only an active user of this company can be given a project")


def _row_to_project(row: Any) -> ProjectInfo:
    return ProjectInfo(
        id=row.id,
        code=row.code,
        name=row.name,
        business_model=row.business_model,
        status=row.status,
        client=row.client,
        contract_value_paise=row.contract_value_paise,
        duration_months=row.duration_months,
        start_date=row.start_date,
        state=row.state,
        location=row.location,
    )


_COLUMNS = (
    "id, code, name, business_model, status, client, contract_value_paise,"
    " duration_months, start_date, state, location"
)


# -- reading ----------------------------------------------------------------------------------


def sees_every_project(db: Session, principal: Principal) -> bool:
    return VIEW_ALL in principal.permissions or SUPER_ADMIN in user_roles(db, principal.user_id)


def visible(db: Session, principal: Principal, project_id: uuid.UUID) -> bool:
    if sees_every_project(db, principal):
        return exists(db, project_id)
    return bool(
        db.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM project_members"
                " WHERE project_id = :p AND user_id = :u)"
            ),
            {"p": project_id, "u": principal.user_id},
        )
    )


def exists(db: Session, project_id: uuid.UUID) -> bool:
    return bool(
        db.scalar(text("SELECT EXISTS (SELECT 1 FROM projects WHERE id = :p)"), {"p": project_id})
    )


def get(db: Session, project_id: uuid.UUID) -> ProjectInfo | None:
    row = db.execute(
        text(f"SELECT {_COLUMNS} FROM projects WHERE id = :p"),  # noqa: S608
        {"p": project_id},
    ).one_or_none()
    return _row_to_project(row) if row else None


def listing(db: Session, principal: Principal, *, status: str | None = None) -> list[ProjectInfo]:
    """The projects this person may see, newest first."""
    where = ["TRUE"]
    params: dict[str, Any] = {}
    if not sees_every_project(db, principal):
        where.append("id IN (SELECT project_id FROM project_members WHERE user_id = :u)")
        params["u"] = principal.user_id
    if status is not None:
        where.append("status = :s")
        params["s"] = status
    sql = (
        f"SELECT {_COLUMNS} FROM projects WHERE {' AND '.join(where)}"  # noqa: S608
        " ORDER BY created_at DESC"
    )
    rows = db.execute(text(sql), params).all()
    return [_row_to_project(r) for r in rows]


def require_visible(db: Session, principal: Principal, project_id: uuid.UUID) -> ProjectInfo:
    """404 — not 403 — for a project the person may not see, so the list of a company's
    projects cannot be probed by anyone holding `projects.view`."""
    if not visible(db, principal, project_id):
        raise NotAvailable()
    project = get(db, project_id)
    if project is None:
        raise NotAvailable()
    return project


def departments(db: Session, project_id: uuid.UUID) -> list[DepartmentInfo]:
    rows = db.execute(
        text(
            "SELECT id, project_id, name, head_user_id, capex_share_bp"
            " FROM project_departments WHERE project_id = :p ORDER BY name"
        ),
        {"p": project_id},
    ).all()
    return [
        DepartmentInfo(r.id, r.project_id, r.name, r.head_user_id, r.capex_share_bp) for r in rows
    ]


def department(db: Session, department_id: uuid.UUID) -> DepartmentInfo | None:
    row = db.execute(
        text(
            "SELECT id, project_id, name, head_user_id, capex_share_bp"
            " FROM project_departments WHERE id = :d"
        ),
        {"d": department_id},
    ).one_or_none()
    return (
        DepartmentInfo(row.id, row.project_id, row.name, row.head_user_id, row.capex_share_bp)
        if row
        else None
    )


def team(db: Session, project_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT user_id, project_role, assigned_at FROM project_members"
            " WHERE project_id = :p ORDER BY project_role, assigned_at"
        ),
        {"p": project_id},
    ).all()
    return [
        {"user_id": r.user_id, "project_role": r.project_role, "assigned_at": r.assigned_at}
        for r in rows
    ]


def members(db: Session, project_id: uuid.UUID, *, role: str | None = None) -> list[uuid.UUID]:
    sql = "SELECT DISTINCT user_id FROM project_members WHERE project_id = :p"
    params: dict[str, Any] = {"p": project_id}
    if role is not None:
        sql += " AND project_role = :r"
        params["r"] = role
    return list(db.scalars(text(sql), params))


def is_member(db: Session, user_id: uuid.UUID, project_id: uuid.UUID) -> bool:
    return bool(
        db.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM project_members"
                " WHERE project_id = :p AND user_id = :u)"
            ),
            {"p": project_id, "u": user_id},
        )
    )


def projects_of(db: Session, user_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        db.scalars(
            text("SELECT DISTINCT project_id FROM project_members WHERE user_id = :u"),
            {"u": user_id},
        )
    )


# -- writing ----------------------------------------------------------------------------------


def create(
    db: Session,
    actor: Principal,
    *,
    code: str,
    name: str,
    business_model: str,
    client: str | None = None,
    contract_value_paise: int | None = None,
    duration_months: int | None = None,
    start_date: date | None = None,
    state: str | None = None,
    location: str | None = None,
) -> ProjectInfo:
    if business_model not in BUSINESS_MODELS:
        raise Conflict(f"business model must be one of {list(BUSINESS_MODELS)}")
    code = code.strip()
    name = name.strip()
    if not code or not name:
        raise Conflict("a project needs a code and a name")
    if db.scalar(text("SELECT 1 FROM projects WHERE code = :c"), {"c": code}):
        raise Conflict(f"project code {code!r} is already used in this company")
    project_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO projects (id, org_id, code, name, business_model, client,"
            " contract_value_paise, duration_months, start_date, state, location, created_by)"
            " VALUES (:id, :org, :code, :name, :model, :client, :value, :months, :start,"
            " :state, :location, :by)"
        ),
        {
            "id": project_id,
            "org": actor.org_id,
            "code": code,
            "name": name,
            "model": business_model,
            "client": client,
            "value": contract_value_paise,
            "months": duration_months,
            "start": start_date,
            "state": state,
            "location": location,
            "by": actor.user_id,
        },
    )
    record(
        db,
        org_id=actor.org_id,
        action="projects.created",
        actor_user_id=actor.user_id,
        subject_type="project",
        subject_id=str(project_id),
        data={"code": code, "name": name, "business_model": business_model},
    )
    publish(
        db,
        org_id=actor.org_id,
        module=MODULE,
        event_type="projects.created",
        version=1,
        payload={"project_id": str(project_id), "code": code, "name": name},
    )
    created = get(db, project_id)
    assert created is not None
    return created


_EDITABLE = {
    "name": "name",
    "client": "client",
    "contract_value_paise": "contract_value_paise",
    "duration_months": "duration_months",
    "start_date": "start_date",
    "state": "state",
    "location": "location",
}


def update(
    db: Session, actor: Principal, project_id: uuid.UUID, changes: dict[str, Any]
) -> ProjectInfo:
    before = get(db, project_id)
    if before is None:
        raise NotAvailable()
    if before.status == "closed":
        raise Conflict("a closed project cannot be edited; reopen it first")
    fields = {k: v for k, v in changes.items() if k in _EDITABLE}
    if not fields:
        return before
    assignments = ", ".join(f"{_EDITABLE[k]} = :{k}" for k in fields)
    db.execute(
        text(f"UPDATE projects SET {assignments} WHERE id = :p"),  # noqa: S608 - keys from _EDITABLE
        {**fields, "p": project_id},
    )
    record(
        db,
        org_id=actor.org_id,
        action="projects.updated",
        actor_user_id=actor.user_id,
        subject_type="project",
        subject_id=str(project_id),
        data={"changed": sorted(fields)},
    )
    after = get(db, project_id)
    assert after is not None
    return after


def set_status(db: Session, actor: Principal, project_id: uuid.UUID, status: str) -> ProjectInfo:
    if status not in STATUSES:
        raise Conflict(f"status must be one of {list(STATUSES)}")
    project = get(db, project_id)
    if project is None:
        raise NotAvailable()
    if project.status == status:
        return project
    if status == "active" and total_share_bp(db, project_id) != FULL_SHARE_BP:
        raise Conflict("a project goes live only when its departments' CAPEX shares total 100%")
    db.execute(
        text(
            "UPDATE projects SET status = :s,"
            " closed_at = CASE WHEN :closing THEN now() ELSE NULL END"
            " WHERE id = :p"
        ),
        {"s": status, "closing": status == "closed", "p": project_id},
    )
    record(
        db,
        org_id=actor.org_id,
        action="projects.status_changed",
        actor_user_id=actor.user_id,
        subject_type="project",
        subject_id=str(project_id),
        data={"from": project.status, "to": status},
    )
    publish(
        db,
        org_id=actor.org_id,
        module=MODULE,
        event_type="projects.status_changed",
        version=1,
        payload={"project_id": str(project_id), "from": project.status, "to": status},
    )
    after = get(db, project_id)
    assert after is not None
    return after


def total_share_bp(db: Session, project_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            text(
                "SELECT coalesce(sum(capex_share_bp), 0) FROM project_departments"
                " WHERE project_id = :p"
            ),
            {"p": project_id},
        )
        or 0
    )


def set_departments(
    db: Session, actor: Principal, project_id: uuid.UUID, rows: list[dict[str, Any]]
) -> list[DepartmentInfo]:
    """Write a project's departments in one go, as the setup wizard does. Shares must
    total exactly 100% (or the project must have no departments at all yet).

    A department that stays keeps its id, because requisitions and budgets point at it: the
    row names it by `id`, or, without one, by its name. One that is left out is removed,
    unless something was already asked for in its name."""
    if get(db, project_id) is None:
        raise NotAvailable()
    names = [str(r.get("name", "")).strip() for r in rows]
    if any(not n for n in names):
        raise Conflict("every department needs a name")
    if len(set(names)) != len(names):
        raise Conflict("two departments of a project cannot share a name")
    shares = [int(r.get("capex_share_bp", 0)) for r in rows]
    if any(s < 0 or s > FULL_SHARE_BP for s in shares):
        raise Conflict("a CAPEX share is between 0% and 100%")
    if rows and sum(shares) != FULL_SHARE_BP:
        raise Conflict(f"CAPEX shares must total 100% (10000 basis points), not {sum(shares)}")
    for row in rows:
        head = row.get("head_user_id")
        if head is not None:
            _require_colleague(db, head)
    before = {d.id: d for d in departments(db, project_id)}
    by_name = {d.name: d.id for d in before.values()}
    given = [r.get("id") for r in rows]
    if any(i is not None and i not in before for i in given) or len(
        {i for i in given if i is not None}
    ) != sum(i is not None for i in given):
        raise Conflict("one of these departments is not of this project; open the page again")
    ids = []
    for i, name in zip(given, names, strict=True):
        same = by_name.get(name)
        ids.append(i or (same if same not in given else None) or uuid.uuid4())
    for gone in before.keys() - set(ids):
        try:
            with db.begin_nested():
                db.execute(text("DELETE FROM project_departments WHERE id = :d"), {"d": gone})
        except IntegrityError as exc:
            raise Conflict(
                f"{before[gone].name} has requisitions, so it cannot be removed; rename it or"
                " give it a share of 0%"
            ) from exc
    # Two departments may swap names, which are unique within the project.
    db.execute(
        text("UPDATE project_departments SET name = CAST(id AS text) WHERE project_id = :p"),
        {"p": project_id},
    )
    for made, row, name, share in zip(ids, rows, names, shares, strict=True):
        db.execute(
            text(
                "INSERT INTO project_departments (id, org_id, project_id, name, head_user_id,"
                " capex_share_bp) VALUES (:id, :org, :p, :name, :head, :share)"
                " ON CONFLICT (id) DO UPDATE SET name = excluded.name,"
                " head_user_id = excluded.head_user_id, capex_share_bp = excluded.capex_share_bp"
            ),
            {
                "id": made,
                "org": actor.org_id,
                "p": project_id,
                "name": name,
                "head": row.get("head_user_id"),
                "share": share,
            },
        )
    record(
        db,
        org_id=actor.org_id,
        action="projects.departments_set",
        actor_user_id=actor.user_id,
        subject_type="project",
        subject_id=str(project_id),
        data={"departments": names, "shares_bp": shares},
    )
    return departments(db, project_id)


def assign(
    db: Session, actor: Principal, *, project_id: uuid.UUID, user_id: uuid.UUID, project_role: str
) -> None:
    """Put a person on a project's team, and give them the `project` scope that the
    approval engine reads, so one action has one effect everywhere."""
    if get(db, project_id) is None:
        raise NotAvailable()
    if project_role not in buyer_role_codes(db):
        raise Conflict(f"unknown role {project_role!r}")
    _require_colleague(db, user_id)
    added = db.scalar(
        text(
            "INSERT INTO project_members (org_id, project_id, user_id, project_role, assigned_by)"
            " VALUES (:org, :p, :u, :r, :by) ON CONFLICT DO NOTHING RETURNING user_id"
        ),
        {
            "org": actor.org_id,
            "p": project_id,
            "u": user_id,
            "r": project_role,
            "by": actor.user_id,
        },
    )
    if added is None:
        return
    grant_scope(db, actor, user_id=user_id, scope_type="project", scope_id=project_id)
    record(
        db,
        org_id=actor.org_id,
        action="projects.member_assigned",
        actor_user_id=actor.user_id,
        subject_type="project",
        subject_id=str(project_id),
        data={"user_id": str(user_id), "project_role": project_role},
    )
    publish(
        db,
        org_id=actor.org_id,
        module=MODULE,
        event_type="projects.member_assigned",
        version=1,
        payload={
            "project_id": str(project_id),
            "user_id": str(user_id),
            "project_role": project_role,
        },
    )


def remove(
    db: Session, actor: Principal, *, project_id: uuid.UUID, user_id: uuid.UUID, project_role: str
) -> None:
    """Take one role off a person. Their project scope goes only when they hold no role on
    the project any more, so removing one of two roles does not blind them to it."""
    gone = db.scalar(
        text(
            "DELETE FROM project_members"
            " WHERE project_id = :p AND user_id = :u AND project_role = :r RETURNING user_id"
        ),
        {"p": project_id, "u": user_id, "r": project_role},
    )
    if gone is None:
        raise NotAvailable()
    if not is_member(db, user_id, project_id):
        revoke_scope(db, actor, user_id=user_id, scope_type="project", scope_id=project_id)
    record(
        db,
        org_id=actor.org_id,
        action="projects.member_removed",
        actor_user_id=actor.user_id,
        subject_type="project",
        subject_id=str(project_id),
        data={"user_id": str(user_id), "project_role": project_role},
    )
    publish(
        db,
        org_id=actor.org_id,
        module=MODULE,
        event_type="projects.member_removed",
        version=1,
        payload={
            "project_id": str(project_id),
            "user_id": str(user_id),
            "project_role": project_role,
        },
    )


def require_super_admin(db: Session, actor: Principal, what: str) -> None:
    if SUPER_ADMIN not in user_roles(db, actor.user_id):
        raise Forbidden(f"only a Super Admin may {what}")
