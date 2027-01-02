"""Purchase orders: the buyer's tab on screen 18, and the vendor's side of an order.

There is no POST that creates a purchase order. The approval generates it (BR-401), so the
only writes here are the company withdrawing one and the vendor confirming or dispatching.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.modules.purchase_orders import events as _events  # noqa: F401

# Importing `events` here is what registers the relay handler - and with it BR-401: the
# module registry imports `api` at start-up, and nothing else would pull `events` in.
from app.modules.purchase_orders import reminders as _reminders  # noqa: F401 - registers the source
from app.modules.purchase_orders import service, terms
from app.platform.entitlements.public import requires

router = APIRouter(prefix="/purchase-orders", tags=["purchase orders"])

Tab = Literal["all", "open", "closed"]
Licensed = Depends(requires(service.CAPABILITY))


def _buyer(ctx: ContextDep) -> RequestContext:
    if ctx.principal.org_kind is not OrgKind.BUYER:
        raise Forbidden()
    return ctx


VIEWERS = {f"purchase_orders.{p}" for p in ("view", "view_all", "cancel", "close")}


def _viewer(ctx: Annotated[RequestContext, Depends(_buyer)]) -> RequestContext:
    if not VIEWERS & set(ctx.principal.permissions):
        raise Forbidden()
    return ctx


def _vendor(ctx: ContextDep) -> RequestContext:
    if ctx.principal.org_kind is not OrgKind.VENDOR:
        raise Forbidden()
    return ctx


ViewerDep = Annotated[RequestContext, Depends(_viewer)]
BuyerDep = Annotated[RequestContext, Depends(_buyer)]
VendorDep = Annotated[RequestContext, Depends(_vendor)]


class CloseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)


class CancelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=1000)


class DispatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dispatched_on: dt.date
    reference: str = Field(min_length=1, max_length=100)
    vehicle: str | None = Field(default=None, max_length=40)


class ForVendorIn(BaseModel):
    """Without a dispatch date it is the vendor's acceptance that is recorded."""

    model_config = ConfigDict(extra="forbid")

    dispatched_on: dt.date | None = None
    reference: str | None = Field(default=None, max_length=100)
    vehicle: str | None = Field(default=None, max_length=40)
    note: str | None = Field(default=None, max_length=500)


Clause = Annotated[str | None, Field(max_length=2000)]


class TermsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    warranty: Clause = None
    late_delivery: Clause = None
    inspection: Clause = None
    delivery: Clause = None
    other: Clause = None


# -- the buyer's side -------------------------------------------------------------------------


@router.get("/counts", dependencies=[Licensed])
def counts(ctx: ViewerDep, project_id: uuid.UUID | None = None) -> dict[str, Any]:
    """Live orders and their value, awaiting acknowledgement, overdue."""
    return service.counts(ctx.db, ctx.principal, project_id=project_id)


@router.get("", dependencies=[Licensed])
def listing(
    ctx: ViewerDep,
    tab: Tab = "all",
    project_id: Annotated[uuid.UUID | None, Query()] = None,
    vendor_org_id: Annotated[uuid.UUID | None, Query()] = None,
) -> list[dict[str, Any]]:
    return service.listing(
        ctx.db, ctx.principal, tab=tab, project_id=project_id, vendor_org_id=vendor_org_id
    )


@router.get("/terms", dependencies=[Licensed])
def standard_terms(ctx: ViewerDep) -> dict[str, str]:
    """The terms printed on every new order."""
    return terms.standard(ctx.db)


@router.put("/terms", dependencies=[Depends(requires(service.CAPABILITY, service.TERMS))])
def put_standard_terms(body: TermsIn, ctx: BuyerDep) -> dict[str, str]:
    return terms.put(ctx.db, ctx.principal, body.model_dump())


@router.get("/{po_id}", dependencies=[Licensed])
def get(po_id: uuid.UUID, ctx: ViewerDep) -> dict[str, Any]:
    return service.get(ctx.db, ctx.principal, po_id)


@router.get("/{po_id}/document", dependencies=[Licensed])
def document(po_id: uuid.UUID, ctx: ViewerDep) -> dict[str, Any]:
    """Everything a printed or saved purchase order needs; the front end renders it."""
    return service.print_view(ctx.db, ctx.principal, po_id)


@router.post("/{po_id}/for-vendor", dependencies=[Licensed])
def record_for_vendor(po_id: uuid.UUID, body: ForVendorIn, ctx: BuyerDep) -> dict[str, Any]:
    """Record a vendor's acceptance or dispatch that came by telephone or on paper."""
    return service.record_for_vendor(ctx.db, ctx.principal, po_id, **body.model_dump())


@router.post("/{po_id}/cancel", dependencies=[Licensed])
def cancel(po_id: uuid.UUID, body: CancelIn, ctx: BuyerDep) -> dict[str, Any]:
    return service.cancel(ctx.db, ctx.principal, po_id, reason=body.reason)


@router.post("/{po_id}/close", dependencies=[Licensed])
def close(po_id: uuid.UUID, body: CloseIn, ctx: BuyerDep) -> dict[str, Any]:
    """Finish an order whose goods have all arrived."""
    return service.close(ctx.db, ctx.principal, po_id, reason=body.reason)


# -- the vendor's side ------------------------------------------------------------------------
#
# Not capability-gated, as on the vendor's side of Vendor Management, the Vendor Portal and
# Quotations: the licence belongs to the buying company, a vendor holds no entitlements of
# its own, and the buyer's entitlement rows are invisible to a vendor tenant session.


@router.get("/vendor/mine")
def my_orders(ctx: VendorDep) -> list[dict[str, Any]]:
    return service.for_vendor(ctx.db, ctx.principal)


@router.get("/vendor/{po_id}")
def my_order(po_id: uuid.UUID, ctx: VendorDep) -> dict[str, Any]:
    return service.vendor_view(ctx.db, ctx.principal, po_id)


@router.post("/vendor/{po_id}/acknowledge")
def acknowledge(po_id: uuid.UUID, ctx: VendorDep) -> dict[str, Any]:
    """BR-402: the vendor confirms the order."""
    return service.acknowledge(ctx.db, ctx.principal, po_id)


@router.post("/vendor/{po_id}/dispatch")
def dispatch(po_id: uuid.UUID, body: DispatchIn, ctx: VendorDep) -> dict[str, Any]:
    return service.record_dispatch(ctx.db, ctx.principal, po_id, **body.model_dump())
