"""The Project Teams screen (screen 8), read side.

Project members live in Ayush's `projects` module and are written through its public
interface (`assign`, `remove`). This module owns **no table and no migration**: it only
puts together what the screen shows, from three public interfaces:

* `projects.public` - the project, who is on it, and which projects a person is on.
* `identity.public` - the person's name and whether their account is active.
* `access.public` - the role codes a project role may be chosen from.
* the store directory port - the project's sites and stores, which belong to Aarya's
  `inventory` module (see `directory.py`). Nothing about a store is stored or changed
  here, and a company without the Inventory licence simply gets none.

The screen itself is **Super Admin only** (`role-screen-access.md`); the endpoints hold
that check. Two further rules are kept here, not re-invented:

1. **The project is still read through `require_visible`**, so a project outside the
   viewer's company answers 404, never 403, and nothing can be probed by trying ids. A
   Super Admin sees every project of their own company, which is what screen 8 needs; an
   employee's own access to their assigned projects is untouched and still lives in
   `projects`.
2. **Another project is listed only if the viewer may see it too.** The screen shows which
   other projects a team member belongs to; a project the viewer has no access to is left
   out silently, with no count and no hint that it exists.

3. **Sites and stores are only read, and never required.** They come from `inventory`
   through the port, under the caller's own row-level security. Where the module is not
   installed, not licensed to this company or switched off, the panel still answers with
   the team and says `stores_available: false` - it does not refuse, and it does not
   report an empty list as "this project has no stores".

Only the name and the account status are reported for a person. E-mail and telephone are
deliberately not here: the screen does not ask for them, and a team list is readable by
every member of a project.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.platform.access.public import buyer_role_codes
from app.platform.identity.public import tenant_users
from app.platform.project_teams.directory import stores_of_project
from app.platform.projects.public import (
    ProjectInfo,
    get,
    projects_of,
    require_visible,
    team,
    visible,
)


def _project_view(project: ProjectInfo) -> dict[str, Any]:
    return {
        "id": str(project.id),
        "code": project.code,
        "name": project.name,
        "status": project.status,
    }


def _people(db: Session) -> dict[uuid.UUID, dict[str, Any]]:
    """Name and account status per user of this company, under the caller's own RLS."""
    found: dict[uuid.UUID, dict[str, Any]] = {}
    for row in tenant_users(db):
        user_id = row["user_id"]
        if isinstance(user_id, uuid.UUID):
            found[user_id] = {"full_name": row["full_name"], "status": row["status"]}
    return found


def _other_projects(
    db: Session,
    principal: Principal,
    *,
    user_id: uuid.UUID,
    this_project: uuid.UUID,
    seen: dict[uuid.UUID, dict[str, Any] | None],
) -> list[dict[str, Any]]:
    """The member's other projects, keeping only the ones the viewer may see as well."""
    others: list[dict[str, Any]] = []
    for project_id in projects_of(db, user_id):
        if project_id == this_project:
            continue
        if project_id not in seen:
            allowed = visible(db, principal, project_id)
            project = get(db, project_id) if allowed else None
            seen[project_id] = _project_view(project) if project is not None else None
        view = seen[project_id]
        if view is not None:
            others.append(view)
    return sorted(others, key=lambda p: p["code"])


def _store_view(row: dict[str, Any]) -> dict[str, Any]:
    """Only what screen 8 lists: which store it is, its kind, and whether it is in use."""
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "kind": row["kind"],
        "active": bool(row["active"]),
    }


def _stores(db: Session, org_id: uuid.UUID, project_id: uuid.UUID) -> dict[str, Any]:
    """The project's sites and stores, named by `inventory`, or nothing available.

    `stores_available` is false only when they cannot be read at all - no Inventory module,
    no licence for this company, or the module switched off. A licensed project that has
    had no store added yet is available with an empty list, which is a different thing and
    the screen can say so.
    """
    rows = stores_of_project(db, org_id, project_id)
    if rows is None:
        return {"stores_available": False, "stores": [], "stores_total": 0, "stores_active": 0}
    listed = [_store_view(row) for row in rows]
    return {
        "stores_available": True,
        "stores": listed,
        "stores_total": len(listed),
        "stores_active": sum(1 for s in listed if s["active"]),
    }


def screen(db: Session, principal: Principal, project_id: uuid.UUID) -> dict[str, Any]:
    """Everything the Project Teams panel shows for one project.

    One entry per person, with every role they hold on this project, so a person who is
    both project manager and engineer-in-charge appears once.
    """
    project = require_visible(db, principal, project_id)
    people = _people(db)
    seen: dict[uuid.UUID, dict[str, Any] | None] = {}
    members: dict[uuid.UUID, dict[str, Any]] = {}
    for row in team(db, project_id):
        user_id = row["user_id"]
        member = members.get(user_id)
        if member is None:
            person = people.get(user_id, {})
            status = person.get("status")
            member = {
                "user_id": str(user_id),
                "full_name": person.get("full_name"),
                "status": status,
                "active": status == "active",
                "roles": [],
                "other_projects": _other_projects(
                    db,
                    principal,
                    user_id=user_id,
                    this_project=project_id,
                    seen=seen,
                ),
            }
            members[user_id] = member
        member["roles"].append(
            {
                "project_role": row["project_role"],
                "assigned_at": row["assigned_at"].isoformat(),
            }
        )
    listed = sorted(members.values(), key=lambda m: (m["full_name"] or "", m["user_id"]))
    return {
        "project": _project_view(project),
        "members": listed,
        "members_total": len(listed),
        "members_active": sum(1 for m in listed if m["active"]),
        **_stores(db, principal.org_id, project_id),
    }


def assignable_roles(db: Session) -> list[str]:
    """The role codes a project role may be set to, so the screen can offer a choice.

    The same list `projects.assign` checks against, read from `access`; this module keeps
    no list of its own and invents no role.
    """
    return sorted(buyer_role_codes(db))
