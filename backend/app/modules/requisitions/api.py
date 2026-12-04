"""Material Requisitions (screen 12): the list, the new-requisition form, and submitting.

Approving happens on the approvals screen, which is `workflow`'s; this module only starts
the request and records what the engine decided.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.errors import Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind

# Importing `events` here is what registers the relay handler: the module registry
# imports `api` at start-up, and nothing else would pull `events` in.
from app.modules.requisitions import events as _events  # noqa: F401
from app.modules.requisitions import service
from app.platform.entitlements.public import requires

router = APIRouter(prefix="/requisitions", tags=["requisitions"])

Kind = Literal["material", "small_store"]
Priority = Literal["critical", "urgent", "normal"]
Status = Literal["draft", "pending_approval", "clarification", "approved", "rejected", "withdrawn"]


def _buyer(ctx: ContextDep) -> RequestContext:
    if ctx.principal.org_kind is not OrgKind.BUYER:
        raise Forbidden()
    return ctx


def _viewer(ctx: Annotated[RequestContext, Depends(_buyer)]) -> RequestContext:
    if not {"requisitions.view", "requisitions.view_all"} & set(ctx.principal.permissions):
        raise Forbidden()
    return ctx


def _raiser(ctx: Annotated[RequestContext, Depends(_buyer)]) -> RequestContext:
    if "requisitions.raise" not in ctx.principal.permissions:
        raise Forbidden()
    return ctx


ViewerCtx = Annotated[RequestContext, Depends(_viewer)]
RaiserCtx = Annotated[RequestContext, Depends(_raiser)]


class NewRequisition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID
    kind: Kind
    quantity: Decimal = Field(gt=0, max_digits=18, decimal_places=3)
    required_by: dt.date
    department_id: uuid.UUID | None = None
    item_id: uuid.UUID | None = None
    description: str | None = Field(default=None, max_length=300)
    uom: str | None = Field(default=None, max_length=16)
    location: str | None = Field(default=None, max_length=160)
    priority: Priority = "normal"
    estimated_rate_paise: int | None = Field(default=None, ge=0)
    specification: str | None = Field(default=None, max_length=4000)
    remarks: str | None = Field(default=None, max_length=4000)

    @model_validator(mode="after")
    def _kind_fields(self) -> NewRequisition:
        if self.kind == "material" and self.item_id is None:
            raise ValueError("a material requisition names a material")
        if self.kind == "small_store" and not self.description:
            raise ValueError("a small-store requisition needs a description")
        return self


class Reason(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)


@router.get("", dependencies=[Depends(requires(service.CAPABILITY))])
def list_requisitions(
    ctx: ViewerCtx,
    project_id: Annotated[uuid.UUID | None, Query()] = None,
    status: Annotated[Status | None, Query()] = None,
    mine: Annotated[bool, Query()] = False,
) -> list[dict[str, Any]]:
    return service.listing(ctx.db, ctx.principal, project_id=project_id, status=status, mine=mine)


@router.get("/summary", dependencies=[Depends(requires(service.CAPABILITY))])
def requisition_summary(
    ctx: ViewerCtx, project_id: Annotated[uuid.UUID | None, Query()] = None
) -> dict[str, Any]:
    """Counts and values per project and per department, for Department Views (screen 9)
    and Projects & Budget (screen 7). Declared before `/{requisition_id}` so the path is
    not read as an id."""
    return service.summary(ctx.db, ctx.principal, project_id=project_id)


@router.post("", status_code=201, dependencies=[Depends(requires(service.CAPABILITY))])
def raise_requisition(body: NewRequisition, ctx: RaiserCtx) -> dict[str, Any]:
    return service.create(ctx.db, ctx.principal, **body.model_dump())


@router.get("/{requisition_id}", dependencies=[Depends(requires(service.CAPABILITY))])
def read_requisition(requisition_id: uuid.UUID, ctx: ViewerCtx) -> dict[str, Any]:
    return service.get(ctx.db, ctx.principal, requisition_id)


@router.post("/{requisition_id}/submit", dependencies=[Depends(requires(service.CAPABILITY))])
def submit_requisition(requisition_id: uuid.UUID, ctx: RaiserCtx) -> dict[str, Any]:
    return service.submit(ctx.db, ctx.principal, requisition_id)


@router.post("/{requisition_id}/withdraw", dependencies=[Depends(requires(service.CAPABILITY))])
def withdraw_requisition(requisition_id: uuid.UUID, body: Reason, ctx: RaiserCtx) -> dict[str, Any]:
    return service.withdraw_requisition(ctx.db, ctx.principal, requisition_id, reason=body.reason)
