"""Dashboard (screen 2) and CEO Summary (screen 3). Read-only: there is no write here.

Both are roll-ups of other modules' records, so neither route may create or change
anything, and no route takes a body. The one POST asks the AI to put the summary into words:
it is a POST because each asking costs money, and it changes no record. What a person sees
is already narrowed twice over: by their permission, and by the project scope each owning
module applies to its own rows - a Project Manager's dashboard counts only the projects they
are on, because that is what
`projects.listing`, `requisitions.summary` and the order readers give them.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query

from app.core.errors import Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.modules.analytics import bell, places, service
from app.platform.ai_gateway import public as ai
from app.platform.entitlements.public import requires

router = APIRouter(prefix="/analytics", tags=["analytics"])

View = Literal["management", "procurement", "engineering", "finance"]
Licensed = Depends(requires(service.CAPABILITY))


def _buyer(ctx: ContextDep) -> RequestContext:
    """A vendor company has no roll-up of its customer's numbers."""
    if ctx.principal.org_kind is not OrgKind.BUYER:
        raise Forbidden()
    return ctx


def _dashboard_reader(ctx: Annotated[RequestContext, Depends(_buyer)]) -> RequestContext:
    if "analytics.dashboard.view" not in ctx.principal.permissions:
        raise Forbidden()
    return ctx


def _ceo_reader(ctx: Annotated[RequestContext, Depends(_buyer)]) -> RequestContext:
    if "analytics.ceo_summary.view" not in ctx.principal.permissions:
        raise Forbidden()
    return ctx


DashboardCtx = Annotated[RequestContext, Depends(_dashboard_reader)]
CeoCtx = Annotated[RequestContext, Depends(_ceo_reader)]


@router.get("/dashboard", dependencies=[Licensed])
def dashboard(
    ctx: DashboardCtx,
    view: Annotated[View | None, Query()] = None,
    project_id: Annotated[uuid.UUID | None, Query()] = None,
    category: Annotated[str | None, Query(max_length=120)] = None,
) -> dict[str, Any]:
    """The dashboard of this person's designation. A Super Admin may ask for any of the four;
    nobody else is shown another department's. It can be narrowed to a project or a category."""
    return service.dashboard(
        ctx.db, ctx.principal, view=view, project_id=project_id, category=category or None
    )


@router.get("/start", dependencies=[Licensed])
def start(
    ctx: Annotated[RequestContext, Depends(_buyer)],
    project_id: Annotated[uuid.UUID | None, Query()] = None,
) -> dict[str, Any]:
    """The first page after signing in. Anybody in the company has it: each step needs the
    permission of its own screen, and a step without it is left out."""
    return service.start(ctx.db, ctx.principal, project_id=project_id)


@router.get("/bell", dependencies=[Licensed])
def notifications_bell(
    ctx: Annotated[RequestContext, Depends(_buyer)],
    project_id: Annotated[uuid.UUID | None, Query()] = None,
) -> dict[str, Any]:
    """What waits for this person now, for the bell in the top bar. Anybody in the company has
    it; each line needs the permission of its own screen."""
    return bell.bell(ctx.db, ctx.principal, project_id=project_id)


def _project_reader(ctx: Annotated[RequestContext, Depends(_buyer)]) -> RequestContext:
    if not {"projects.view", "projects.view_all"} & set(ctx.principal.permissions):
        raise Forbidden()
    return ctx


ProjectCtx = Annotated[RequestContext, Depends(_project_reader)]


@router.get("/departments", dependencies=[Licensed])
def department_views(ctx: ProjectCtx, project_id: uuid.UUID) -> dict[str, Any]:
    """Department Views: each department's requisitions, deliveries and budget, and the
    project's stores. Whoever is kept to certain departments sees only those."""
    return places.departments(ctx.db, ctx.principal, project_id)


@router.get("/departments/stores/{store_id}", dependencies=[Licensed])
def store_view(store_id: uuid.UUID, ctx: ProjectCtx, project_id: uuid.UUID) -> dict[str, Any]:
    """One store of Department Views: stock, deliveries, receipts and what was asked for."""
    return dict(places.store(ctx.db, ctx.principal, project_id, store_id))


@router.get("/ceo-summary", dependencies=[Licensed])
def ceo_summary(
    ctx: CeoCtx, project_id: Annotated[uuid.UUID | None, Query()] = None
) -> dict[str, Any]:
    """One page for the whole company, or for one project of it: every project, every
    department, and what is absent."""
    return service.ceo_summary(ctx.db, ctx.principal, project_id=project_id)


@router.post("/ceo-summary/explain", dependencies=[Licensed])
def explain_ceo_summary(
    ctx: CeoCtx, project_id: Annotated[uuid.UUID | None, Query()] = None
) -> dict[str, Any]:
    """The same summary put into words by AI. The figures stay as they are."""
    return ai.explain(
        ctx.db,
        capability="company.summarise.v1",
        org_id=ctx.principal.org_id,
        user_id=ctx.principal.user_id,
        data=service.ceo_summary(ctx.db, ctx.principal, project_id=project_id),
    )
