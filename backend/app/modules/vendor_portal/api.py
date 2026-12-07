"""Vendor Portal (screen 14): RFQ inbox, quotations, purchase orders and dashboard boxes.
Vendors only."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query

from app.core.errors import Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind

# Importing `events` here registers the relay handlers: the module registry imports `api`
# at start-up, and nothing else would pull `events` in.
from app.modules.vendor_portal import events as _events  # noqa: F401
from app.modules.vendor_portal import service

router = APIRouter(prefix="/portal", tags=["vendor portal"])


def _vendor(ctx: ContextDep) -> RequestContext:
    if ctx.principal.org_kind is not OrgKind.VENDOR:
        raise Forbidden()
    return ctx


VendorCtx = Annotated[RequestContext, Depends(_vendor)]


@router.get("/dashboard")
def dashboard(ctx: VendorCtx) -> dict[str, Any]:
    return service.dashboard(ctx.db, ctx.principal)


@router.get("/rfqs")
def rfqs(
    ctx: VendorCtx,
    status: Annotated[Literal["open", "closed"] | None, Query()] = None,
    company: Annotated[uuid.UUID | None, Query()] = None,
) -> list[dict[str, Any]]:
    return service.invitations(ctx.db, status=status, company_org_id=company)


@router.get("/rfqs/{rfq_id}")
def rfq(rfq_id: uuid.UUID, ctx: VendorCtx) -> dict[str, Any]:
    return service.invitation(ctx.db, rfq_id)


@router.get("/quotations")
def quotations(ctx: VendorCtx) -> list[dict[str, Any]]:
    """This vendor's quotes, newest first. Placing one: `POST /quotations/rfqs/{id}/quote`."""
    return service.quotations(ctx.db)


@router.get("/quotations/{quotation_id}/document")
def quotation_document(quotation_id: uuid.UUID, ctx: VendorCtx) -> dict[str, Any]:
    """What the quotation PDF shows (prototype "PDF" button)."""
    return service.quotation_document(ctx.db, quotation_id)


@router.get("/purchase-orders")
def purchase_orders(
    ctx: VendorCtx,
    status: Annotated[Literal["open", "closed", "cancelled"] | None, Query()] = None,
) -> list[dict[str, Any]]:
    """The "Purchase orders" tab. Acknowledge and dispatch:
    `POST /purchase-orders/vendor/{id}/acknowledge` and `.../dispatch` (Purchase Orders)."""
    return service.purchase_orders(ctx.db, ctx.principal, status=status)


@router.get("/purchase-orders/{po_id}")
def purchase_order(po_id: uuid.UUID, ctx: VendorCtx) -> dict[str, Any]:
    return service.purchase_order(ctx.db, ctx.principal, po_id)
