"""Project Teams endpoints (screen 8), read-only.

Assigning and removing a person already live in `projects`
(`POST`/`DELETE /projects/{id}/team`, permission `projects.team.manage`) and are not
repeated here. These endpoints only read, with the same permission as the project read
itself: `projects.view` or `projects.view_all`, and the project must be one the viewer may
see, so an ordinary user reaches only the projects they are assigned to.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends

from app.core.errors import Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.platform.project_teams import service

router = APIRouter(tags=["project-teams"])

READS = frozenset({"projects.view", "projects.view_all"})


def _viewer(ctx: ContextDep) -> RequestContext:
    if ctx.principal.org_kind is not OrgKind.BUYER:
        raise Forbidden()
    if not READS & set(ctx.principal.permissions):
        raise Forbidden()
    return ctx


ViewerCtx = Annotated[RequestContext, Depends(_viewer)]


@router.get("/project-teams/roles")
def list_assignable_roles(ctx: ViewerCtx) -> dict[str, list[str]]:
    """The role codes a person may be given on a project (e.g. project manager,
    engineer-in-charge), so the screen can offer the same list the assignment checks."""
    return {"roles": service.assignable_roles(ctx.db)}


@router.get("/project-teams/{project_id}")
def read_project_team(project_id: uuid.UUID, ctx: ViewerCtx) -> dict[str, Any]:
    """One project's team: each person once, with their roles on this project, whether
    their account is active, and which other projects they are on.

    Another project is listed only when the viewer may see it as well. A project the viewer
    may not see answers 404.
    """
    return service.screen(ctx.db, ctx.principal, project_id)
