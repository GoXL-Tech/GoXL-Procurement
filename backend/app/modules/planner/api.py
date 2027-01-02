"""AI Procurement Planner (screen 6): a project's plan, its dates and its nudges.

Who may do what follows `role-screen-access.md`. Seeing the plan is the nine roles ticked
on its row. **Keeping the plan has no row in the action table**, so it is given to the
people who raise requisitions - the plan is the thing that becomes one - and that
assumption is written down as an open question rather than buried here. Telling
engineering follows the documented "Send notifications" row.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.modules.planner import service
from app.platform.entitlements.public import requires

router = APIRouter(prefix="/planner", tags=["planner"])
Licensed = Depends(requires(service.CAPABILITY))


def _buyer(ctx: ContextDep) -> RequestContext:
    """A vendor company has no procurement plan of its customer's."""
    if ctx.principal.org_kind is not OrgKind.BUYER:
        raise Forbidden()
    return ctx


def _needs(permission: str) -> Any:
    def dependency(ctx: Annotated[RequestContext, Depends(_buyer)]) -> RequestContext:
        if permission not in ctx.principal.permissions:
            raise Forbidden()
        return ctx

    return dependency


ViewerCtx = Annotated[RequestContext, Depends(_needs("planner.view"))]
ManagerCtx = Annotated[RequestContext, Depends(_needs("planner.manage"))]
NotifierCtx = Annotated[RequestContext, Depends(_needs("planner.notify"))]


class PlanItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_line_id: uuid.UUID
    quantity: Decimal = Field(gt=0, max_digits=18, decimal_places=3)
    needed_on_site: dt.date
    lead_time_days: int = Field(ge=0, le=3650)
    note: str | None = Field(default=None, max_length=500)
    department_id: uuid.UUID | None = None


class PlanItemPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quantity: Decimal | None = Field(default=None, gt=0, max_digits=18, decimal_places=3)
    needed_on_site: dt.date | None = None
    lead_time_days: int | None = Field(default=None, ge=0, le=3650)
    note: str | None = Field(default=None, max_length=500)
    department_id: uuid.UUID | None = None


class FromBoqIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_date: dt.date | None = None
    months: int | None = Field(default=None, gt=0, le=600)


@router.get("/all", dependencies=[Licensed])
def all_projects(ctx: ViewerCtx) -> dict[str, Any]:
    """Every live project's plan in one list, each material once."""
    return service.everywhere(ctx.db, ctx.principal)


@router.post("/projects/{project_id}/from-boq", dependencies=[Licensed])
def plan_from_boq(project_id: uuid.UUID, body: FromBoqIn, ctx: ManagerCtx) -> dict[str, int]:
    """Plan every approved item that is not planned yet, from the project's start and length."""
    return service.from_boq(ctx.db, ctx.principal, project_id, **body.model_dump())


@router.post("/projects/{project_id}/notify", dependencies=[Licensed])
def notify_all_due(project_id: uuid.UUID, ctx: NotifierCtx) -> dict[str, Any]:
    """Tell the team about everything that is due and was not told about yet."""
    return service.nudge_due(ctx.db, ctx.principal, project_id)


@router.get("/projects/{project_id}", dependencies=[Licensed])
def project_plan(project_id: uuid.UUID, ctx: ViewerCtx) -> dict[str, Any]:
    """The plan table, the counts above it, and what this screen cannot show."""
    return service.plan(ctx.db, ctx.principal, project_id)


@router.get("/projects/{project_id}/log", dependencies=[Licensed])
def notification_log(project_id: uuid.UUID, ctx: ViewerCtx) -> list[dict[str, Any]]:
    """The Notification log tab: what engineering was told, and when."""
    return service.log(ctx.db, ctx.principal, project_id)


@router.post("/projects/{project_id}/items", status_code=201, dependencies=[Licensed])
def add_item(project_id: uuid.UUID, body: PlanItemIn, ctx: ManagerCtx) -> dict[str, Any]:
    return service.add(
        ctx.db,
        ctx.principal,
        project_id=project_id,
        project_line_id=body.project_line_id,
        quantity=body.quantity,
        needed_on_site=body.needed_on_site,
        lead_time_days=body.lead_time_days,
        note=body.note,
        department_id=body.department_id,
    )


@router.patch("/items/{item_id}", dependencies=[Licensed])
def change_item(item_id: uuid.UUID, body: PlanItemPatch, ctx: ManagerCtx) -> dict[str, Any]:
    return service.change(
        ctx.db,
        ctx.principal,
        item_id,
        quantity=body.quantity,
        needed_on_site=body.needed_on_site,
        lead_time_days=body.lead_time_days,
        note=body.note,
        department_id=body.department_id,
    )


@router.delete("/items/{item_id}", status_code=204, dependencies=[Licensed])
def remove_item(item_id: uuid.UUID, ctx: ManagerCtx) -> None:
    service.remove(ctx.db, ctx.principal, item_id)


@router.post("/items/{item_id}/notify", dependencies=[Licensed])
def notify(item_id: uuid.UUID, ctx: NotifierCtx) -> dict[str, Any]:
    """Tell the project's team that this material is due to be procured."""
    return service.nudge(ctx.db, ctx.principal, item_id)
