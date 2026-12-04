"""Public interface of projects (every module may use it).

Projects are the spine of the buying flow, so most modules need to read one, and two
screens that belong to other people write through here rather than touching the tables:

- **Project Teams (Savitri):** `assign`, `remove`, `team`, `set_departments`.
- **Requisitions, CAPEX, RFQ, orders (Ayush):** `exists`, `get`, `visible`, `departments`.
- **Approvals (Aarya):** project roles are read from access scopes, which `assign` keeps
  in step, so nothing here is needed for the chain itself.
- **Reports (Aarya):** `listing` honours who may see which project.

`visible` and `require_visible` answer "may this person see this project at all". A person
with `projects.view_all` sees every project of the company; everyone else sees the ones
they are assigned to. A project they may not see reports 404, not 403, so the list of a
company's projects cannot be probed.
"""

from __future__ import annotations

from app.platform.projects.service import (
    BUSINESS_MODELS,
    FULL_SHARE_BP,
    STATUSES,
    DepartmentInfo,
    ProjectInfo,
    assign,
    create,
    department,
    departments,
    exists,
    get,
    is_member,
    listing,
    members,
    projects_of,
    remove,
    require_visible,
    sees_every_project,
    set_departments,
    set_status,
    team,
    total_share_bp,
    update,
    visible,
)

__all__ = [
    "BUSINESS_MODELS",
    "FULL_SHARE_BP",
    "STATUSES",
    "DepartmentInfo",
    "ProjectInfo",
    "assign",
    "create",
    "department",
    "departments",
    "exists",
    "get",
    "is_member",
    "listing",
    "members",
    "projects_of",
    "remove",
    "require_visible",
    "sees_every_project",
    "set_departments",
    "set_status",
    "team",
    "total_share_bp",
    "update",
    "visible",
]
