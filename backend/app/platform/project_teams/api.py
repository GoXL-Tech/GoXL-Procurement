"""Project Teams endpoints (screen 8), read-only.

**Super Admin only.** `role-screen-access.md` gives screen 8 to the Super Admin and to
nobody else, so these endpoints ask the company's own role list, through the same check the
rest of the codebase uses (`access.public`: `SUPER_ADMIN in user_roles(...)`). No new
permission and no new role is invented.

This changes nothing for an employee's own work: project reads for everyone else stay where
they always were, on `projects` (`GET /projects`, `GET /projects/{id}`,
`GET /projects/{id}/team`), where a person still sees exactly the projects they are
assigned to. Assigning and removing a person also stay there
(`POST`/`DELETE /projects/{id}/team`, permission `projects.team.manage`); nothing is
repeated here, and these endpoints only read.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends

from app.core.errors import Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.platform.access.public import SUPER_ADMIN, user_roles
from app.platform.project_teams import service

router = APIRouter(tags=["project-teams"])


def _super_admin(ctx: ContextDep) -> RequestContext:
    """Screen 8 belongs to the Super Admin alone (`role-screen-access.md`).

    The role is read from the company's own role list, the same way every other Super
    Admin-only action in this codebase reads it, so a company that renames or re-grants the
    role needs no change here.
    """
    if ctx.principal.org_kind is not OrgKind.BUYER:
        raise Forbidden()
    if SUPER_ADMIN not in user_roles(ctx.db, ctx.principal.user_id):
        raise Forbidden("only a Super Admin may see project teams")
    return ctx


ViewerCtx = Annotated[RequestContext, Depends(_super_admin)]


@router.get("/project-teams/roles")
def list_assignable_roles(ctx: ViewerCtx) -> dict[str, list[str]]:
    """The role codes a person may be given on a project (e.g. project manager,
    engineer-in-charge), so the screen can offer the same list the assignment checks.

    Super Admin only, like the rest of this screen.
    """
    return {"roles": service.assignable_roles(ctx.db)}


@router.get("/project-teams/{project_id}")
def read_project_team(project_id: uuid.UUID, ctx: ViewerCtx) -> dict[str, Any]:
    """One project's team: each person once, with their roles on this project, whether
    their account is active, and which other projects they are on.

    Super Admin only. A project of another company answers 404, never 403, so one company's
    projects cannot be probed from another.
    """
    return service.screen(ctx.db, ctx.principal, project_id)
