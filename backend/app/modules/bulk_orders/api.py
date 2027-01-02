"""Bulk Orders & Site Call-offs screen (prototype `p-bulk`)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.core.http import RequestContext
from app.modules.bulk_orders import events as _events  # noqa: F401 - registers the handler
from app.modules.bulk_orders import reminders as _reminders  # noqa: F401 - registers the source
from app.modules.bulk_orders import service
from app.platform.entitlements.public import requires

router = APIRouter(tags=["bulk-orders"])
CAP = service.CAPABILITY
ViewCtx = Annotated[RequestContext, Depends(requires(CAP, "bulk_orders.view"))]
CreateCtx = Annotated[RequestContext, Depends(requires(CAP, "bulk_orders.create"))]
AllocateCtx = Annotated[RequestContext, Depends(requires(CAP, "bulk_orders.allocate"))]
ReleaseCtx = Annotated[RequestContext, Depends(requires(CAP, "bulk_orders.release"))]
Qty = Annotated[str, Field(min_length=1, max_length=20)]
Paise = Annotated[int, Field(ge=0, le=10**13)]


def _run(fn: Callable[..., dict[str, Any]], *args: Any, **kwargs: Any) -> dict[str, Any]:
    try:
        return fn(*args, **kwargs)
    except service.InvalidBulkOrder as exc:
        raise HTTPException(422, str(exc)) from exc


class AllocationIn(BaseModel):
    model_config = {"extra": "forbid"}
    project_id: uuid.UUID
    store_id: uuid.UUID | None = None
    quantity: Qty


Allocations = Annotated[list[AllocationIn], Field(max_length=service.MAX_ALLOCATIONS)]


class BulkOrderIn(BaseModel):
    model_config = {"extra": "forbid"}
    item_id: uuid.UUID
    vendor_org_id: uuid.UUID
    quantity: Qty
    rate_paise: Annotated[int, Field(gt=0, le=10**13)]
    reference_project_id: uuid.UUID | None = None
    gst_bp: Annotated[int, Field(ge=0, le=2800)]
    freight_per_unit_paise: Paise = 0
    advance_bp: Annotated[int, Field(ge=0, le=10000)] = 0
    credit_days: Annotated[int, Field(ge=0, le=365)] = 0
    valid_till: date
    call_off_notice_days: Annotated[int, Field(ge=0, le=180)] = 0
    min_call_off_qty: Qty | None = None
    terms: Annotated[str | None, Field(max_length=4000)] = None
    allocations: Allocations = []


class AllocateIn(BaseModel):
    model_config = {"extra": "forbid"}
    allocations: Allocations


class CallOffIn(BaseModel):
    model_config = {"extra": "forbid"}
    allocation_id: uuid.UUID
    quantity: Qty
    required_by: date
    department_id: uuid.UUID | None = None
    requisition_id: uuid.UUID | None = None
    remarks: Annotated[str | None, Field(max_length=1000)] = None


class CloseIn(BaseModel):
    model_config = {"extra": "forbid"}
    reason: Annotated[str, Field(min_length=1, max_length=1000)]


def _dump(items: list[AllocationIn]) -> list[dict[str, Any]]:
    return [a.model_dump() for a in items]


@router.get("/bulk-orders/summary")
def summary(ctx: ViewCtx, project_id: uuid.UUID | None = None) -> dict[str, Any]:
    """The four boxes at the top of the screen."""
    return service.summary(ctx.db, ctx.principal, project_id)


@router.get("/bulk-orders")
def orders(
    ctx: ViewCtx,
    tab: Literal["active", "all"] = "all",
    project_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    return service.listing(ctx.db, ctx.principal, tab=tab, project_id=project_id)


@router.get("/bulk-orders/before-ordering")
def before_ordering(
    item_id: uuid.UUID, ctx: CreateCtx, reference_project_id: uuid.UUID | None = None
) -> dict[str, Any]:
    """The approval limit and the normal rate, while a bulk order is being written."""
    return service.before_ordering(ctx.db, ctx.principal, item_id, reference_project_id)


@router.get("/bulk-orders/call-offs")
def call_offs(ctx: ViewCtx) -> list[dict[str, Any]]:
    """The "Call-off POs" tab."""
    return service.call_off_listing(ctx.db, ctx.principal)


@router.get("/bulk-orders/billing")
def billing(ctx: ViewCtx) -> dict[str, Any]:
    """The "Billing by site" tab: only the quantity a site takes is billed, to that site."""
    return service.billing(ctx.db, ctx.principal)


@router.get("/bulk-orders/{order_id}/billing")
def order_billing(order_id: uuid.UUID, ctx: ViewCtx) -> dict[str, Any]:
    """One order's "Billing" panel."""
    return service.billing(ctx.db, ctx.principal, order_id=order_id)


@router.get("/bulk-orders/sites/{project_id}")
def sites(project_id: uuid.UUID, ctx: ViewCtx) -> list[dict[str, Any]]:
    """Where a project can take an allocation: its sites and stores."""
    return service.sites(ctx.db, ctx.principal, project_id)


@router.post("/bulk-orders", status_code=201)
def create(body: BulkOrderIn, ctx: CreateCtx) -> dict[str, Any]:
    """ "Direct bulk order (known vendor)", with its site allocations."""
    data = body.model_dump()
    data["allocations"] = _dump(body.allocations)
    return _run(service.create, ctx.db, ctx.principal, data)


@router.get("/bulk-orders/{order_id}")
def order(order_id: uuid.UUID, ctx: ViewCtx) -> dict[str, Any]:
    return service.detail(ctx.db, ctx.principal, order_id)


@router.put("/bulk-orders/{order_id}/allocations")
def allocate(order_id: uuid.UUID, body: AllocateIn, ctx: AllocateCtx) -> dict[str, Any]:
    """ "Assign / change site quantities": the whole allocation."""
    return _run(service.allocate, ctx.db, ctx.principal, order_id, _dump(body.allocations))


@router.post("/bulk-orders/{order_id}/call-offs", status_code=201)
def call_off(order_id: uuid.UUID, body: CallOffIn, ctx: ReleaseCtx) -> dict[str, Any]:
    """ "Send call-off to vendor": part of a site's allocation, at the bulk rate."""
    fields = body.model_dump(exclude={"allocation_id"})
    return _run(service.call_off, ctx.db, ctx.principal, order_id, body.allocation_id, fields)


@router.post("/bulk-orders/{order_id}/close")
def close(order_id: uuid.UUID, body: CloseIn, ctx: CreateCtx) -> dict[str, Any]:
    """ "Close remaining balance"."""
    return _run(service.close, ctx.db, ctx.principal, order_id, reason=body.reason)
