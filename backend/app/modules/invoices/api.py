"""Purchase invoices and the three-way match (tab "Invoices & 3-way match" of "POs,
Delivery & Invoices"), and the vendor's side in the portal."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.core.db import set_tenant_context
from app.core.errors import Forbidden, NotAvailable
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.modules.invoices import events as _events  # noqa: F401

# Importing these registers the payables sources and the relay handler: the module
# registry imports `api` at start-up, and nothing else would pull them in.
from app.modules.invoices import reminders as _reminders  # noqa: F401 - registers the source
from app.modules.invoices import service
from app.modules.invoices import sources as _sources  # noqa: F401
from app.modules.payables.public import InvalidPayment
from app.modules.purchase_orders.public import for_vendor as vendor_orders
from app.platform.entitlements.public import ensure_available, requires

router = APIRouter(prefix="/invoices", tags=["invoices"])

Ctx = Annotated[RequestContext, Depends(requires(service.CAPABILITY))]
MAX_FILE_BYTES = 10 * 1024 * 1024
Mode = Literal["neft", "rtgs", "imps", "upi", "cheque", "demand_draft"]
Status = Literal["to_action", "submitted", "mismatch", "verified", "approved", "paid", "returned"]


class LineIn(BaseModel):
    model_config = {"extra": "forbid"}
    line_ref: Annotated[int, Field(ge=1)]
    qty: Annotated[str, Field(max_length=20)]
    rate_paise: Annotated[int, Field(gt=0, le=10**13)]


class InvoiceIn(BaseModel):
    model_config = {"extra": "forbid"}
    invoice_no: Annotated[str, Field(min_length=1, max_length=40)]
    invoice_date: date
    lines: Annotated[list[LineIn], Field(min_length=1, max_length=200)]
    freight_paise: Annotated[int, Field(ge=0, le=10**13)] = 0


class NoteIn(BaseModel):
    model_config = {"extra": "forbid"}
    note: Annotated[str, Field(min_length=1, max_length=1000)]


class ReasonIn(BaseModel):
    model_config = {"extra": "forbid"}
    reason: Annotated[str, Field(min_length=1, max_length=1000)]


class PayIn(BaseModel):
    model_config = {"extra": "forbid"}
    paid_on: date
    mode: Mode
    utr: Annotated[str | None, Field(default=None, max_length=40)] = None


def _run(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except (service.InvalidInvoice, InvalidPayment) as exc:
        raise HTTPException(422, str(exc)) from exc


def _body(body: InvoiceIn) -> dict[str, Any]:
    data = body.model_dump()
    data["lines"] = [dict(x) for x in data["lines"]]
    return data


# -- vendor side (before /{invoice_id} so "me" is never read as an id) -----------------------


def _vendor(ctx: ContextDep) -> RequestContext:
    if ctx.principal.org_kind is not OrgKind.VENDOR:
        raise Forbidden()
    return ctx


VendorCtx = Annotated[RequestContext, Depends(_vendor)]


def _as_company(ctx: RequestContext, po_id: uuid.UUID, fn: Callable[[uuid.UUID], Any]) -> Any:
    """Act on one of the vendor's own purchase orders inside the buying company's records,
    then return to the vendor's own context."""
    mine = {str(o["id"]): o for o in vendor_orders(ctx.db, ctx.principal)}
    order = mine.get(str(po_id))
    if order is None:
        raise NotAvailable()
    company = uuid.UUID(str(order["company_org_id"]))
    set_tenant_context(
        ctx.db, org_id=company, org_kind=OrgKind.BUYER, user_id=ctx.principal.user_id
    )
    try:
        ensure_available(ctx.db, company, service.CAPABILITY)
        return fn(company)
    finally:
        set_tenant_context(
            ctx.db,
            org_id=ctx.principal.org_id,
            org_kind=OrgKind.VENDOR,
            user_id=ctx.principal.user_id,
        )


@router.get("/me")
def my_invoices(ctx: VendorCtx) -> list[dict[str, Any]]:
    """The vendor's own invoices across the companies it supplies, with their status."""
    return service.for_vendor(ctx.db)


@router.get("/me/{invoice_id}/file")
def my_bill_file(invoice_id: uuid.UUID, ctx: VendorCtx) -> dict[str, str]:
    """A short-lived link to open the bill file of one of the vendor's own invoices."""
    return service.vendor_bill_link(ctx.db, ctx.principal, invoice_id)


@router.get("/me/orders/{po_id}")
def my_order(po_id: uuid.UUID, ctx: VendorCtx) -> dict[str, Any]:
    """What can still be invoiced on one of the vendor's purchase orders."""

    def act(company: uuid.UUID) -> dict[str, Any]:
        return service.for_order(ctx.db, service.company_reader(company), po_id)

    result: dict[str, Any] = _as_company(ctx, po_id, act)
    return result


@router.post("/me/orders/{po_id}", status_code=201)
def vendor_submit(po_id: uuid.UUID, body: InvoiceIn, ctx: VendorCtx) -> dict[str, Any]:
    """The vendor submits its tax invoice against its purchase order (BR-501..503 apply)."""

    def act(company: uuid.UUID) -> dict[str, Any]:
        view: dict[str, Any] = _run(
            service.submit,
            ctx.db,
            company,
            ctx.principal.user_id,
            po_id,
            by_vendor=True,
            **_body(body),
        )
        return {k: v for k, v in view.items() if k in service.VENDOR_FIELDS}

    result: dict[str, Any] = _as_company(ctx, po_id, act)
    return result


# -- the company's side ----------------------------------------------------------------------


@router.get("/summary")
def summary(ctx: Ctx, project_id: uuid.UUID | None = None) -> dict[str, Any]:
    """The count box "Invoices to action" (with mismatches) and the count per status."""
    return service.summary(ctx.db, ctx.principal, project_id)


@router.get("")
def listing(
    ctx: Ctx,
    status: Status | None = None,
    po_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    """The Invoices & 3-way match tab. `status=to_action`: submitted, mismatch, verified and
    approved."""
    return service.listing(ctx.db, ctx.principal, status=status, po_id=po_id, project_id=project_id)


@router.get("/orders/{po_id}")
def for_order(po_id: uuid.UUID, ctx: Ctx) -> dict[str, Any]:
    """The "Record invoice" form: per PO line the ordered, GRN-accepted and already invoiced
    quantity, and whether the order can be invoiced now."""
    return service.for_order(ctx.db, ctx.principal, po_id)


@router.post("/orders/{po_id}", status_code=201)
def record(po_id: uuid.UUID, body: InvoiceIn, ctx: Ctx) -> dict[str, Any]:
    """Accounts records the vendor's invoice on its behalf (normally the vendor submits it
    from the portal)."""
    service.require_verify(ctx.principal)
    for_order(po_id, ctx)  # the order must be one this person may see
    result: dict[str, Any] = _run(
        service.submit,
        ctx.db,
        ctx.principal.org_id,
        ctx.principal.user_id,
        po_id,
        by_vendor=False,
        **_body(body),
    )
    return result


@router.get("/{invoice_id}")
def get(invoice_id: uuid.UUID, ctx: Ctx) -> dict[str, Any]:
    """One invoice: PO, GRN and invoice side by side with the match's checks and issues."""
    return service.get(ctx.db, ctx.principal, invoice_id)


@router.get("/{invoice_id}/file")
def bill_file(invoice_id: uuid.UUID, ctx: Ctx) -> dict[str, str]:
    """A short-lived link (five minutes, this person only) to open the invoice's bill file."""
    return service.bill_link(ctx.db, ctx.principal, invoice_id)


@router.post("/{invoice_id}/file")
async def attach(
    invoice_id: uuid.UUID, ctx: Ctx, file: Annotated[UploadFile, File()]
) -> dict[str, Any]:
    """The invoice's PDF or photo."""
    service.require_verify(ctx.principal)
    service.get(ctx.db, ctx.principal, invoice_id)
    data = await file.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(413, "the file is larger than 10 MB")
    result: dict[str, Any] = _run(
        service.attach, ctx.db, ctx.principal, invoice_id, file.filename or "invoice", data
    )
    return result


@router.post("/{invoice_id}/verify")
def verify(invoice_id: uuid.UUID, ctx: Ctx) -> dict[str, Any]:
    """Run the three-way match (BR-501): verified (sent for payment approval) or mismatch."""
    service.get(ctx.db, ctx.principal, invoice_id)
    result: dict[str, Any] = _run(service.run_verification, ctx.db, ctx.principal, invoice_id)
    return result


@router.post("/{invoice_id}/override")
def override(invoice_id: uuid.UUID, body: NoteIn, ctx: Ctx) -> dict[str, Any]:
    """Override a mismatch with a mandatory comment (BR-502)."""
    service.get(ctx.db, ctx.principal, invoice_id)
    result: dict[str, Any] = _run(service.override, ctx.db, ctx.principal, invoice_id, body.note)
    return result


@router.post("/{invoice_id}/return")
def return_to_vendor(invoice_id: uuid.UUID, body: ReasonIn, ctx: Ctx) -> dict[str, Any]:
    """Send the invoice back to the vendor for correction; its number is free again."""
    service.get(ctx.db, ctx.principal, invoice_id)
    result: dict[str, Any] = _run(
        service.return_to_vendor, ctx.db, ctx.principal, invoice_id, body.reason
    )
    return result


@router.post("/{invoice_id}/pay")
def pay(invoice_id: uuid.UUID, body: PayIn, ctx: Ctx) -> dict[str, Any]:
    """Accounts records the payment of an approved invoice with mode and UTR (BR-507: the
    platform never sends money)."""
    service.get(ctx.db, ctx.principal, invoice_id)
    result: dict[str, Any] = _run(
        service.pay, ctx.db, ctx.principal, invoice_id, **body.model_dump()
    )
    return result
