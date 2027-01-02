"""Service Orders screen and the vendor's "Service orders" tab in the Vendor Portal."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import set_tenant_context
from app.core.errors import Forbidden, NotAvailable
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.modules.payables.public import InvalidPayment
from app.modules.service_orders import equipment, finance, service, standards
from app.modules.vendors.public import companies_of_vendor
from app.platform.entitlements.public import requires

router = APIRouter(tags=["service-orders"])
CAP = service.CAPABILITY
ViewCtx = Annotated[RequestContext, Depends(requires(CAP, "service_orders.view"))]
CreateCtx = Annotated[RequestContext, Depends(requires(CAP, "service_orders.create"))]
CertifyCtx = Annotated[RequestContext, Depends(requires(CAP, "service_orders.certify"))]
ApproveCtx = Annotated[RequestContext, Depends(requires(CAP, "service_orders.approve"))]
# Finance review, payment and retention release: Accounts (prototype ACT verify_inv / pay).
FinanceCtx = Annotated[RequestContext, Depends(requires(CAP, "payables.pay"))]
Mode = Literal["neft", "rtgs", "imps", "upi", "cheque", "demand_draft"]
Text = Annotated[str | None, Field(default=None, max_length=2000)]
Qty = Annotated[str, Field(max_length=20)]


def _run(fn: Callable[..., dict[str, Any]], *args: Any, **kwargs: Any) -> dict[str, Any]:
    try:
        return fn(*args, **kwargs)
    except (service.InvalidOrder, InvalidPayment) as exc:
        raise HTTPException(422, str(exc)) from exc


class LineIn(BaseModel):
    model_config = {"extra": "forbid"}
    item_id: uuid.UUID
    qty: Qty
    rate_paise: Annotated[int, Field(gt=0, le=10**13)]


class OrderFields(BaseModel):
    model_config = {"extra": "forbid"}
    title: Annotated[str | None, Field(default=None, min_length=2, max_length=200)] = None
    scope: Annotated[str | None, Field(default=None, max_length=4000)] = None
    site: Annotated[str | None, Field(default=None, max_length=200)] = None
    project_id: uuid.UUID | None = None
    gst_bp: Annotated[int | None, Field(default=None, ge=0, le=2800)] = None
    tds_bp: Annotated[int | None, Field(default=None, ge=0, le=3000)] = None
    tds_section: Literal["194C_individual", "194C_company", "194J", "none"] | None = None
    retention_bp: Annotated[int | None, Field(default=None, ge=0, le=2500)] = None
    pay_days: Annotated[int | None, Field(default=None, ge=0, le=365)] = None
    start_date: date | None = None
    end_date: date | None = None
    terms: Text = None
    work_type: Literal["labour_only", "with_material"] | None = None


class OrderIn(OrderFields):
    requisition_id: uuid.UUID | None = None
    vendor_org_id: uuid.UUID
    title: Annotated[str, Field(min_length=2, max_length=200)]
    lines: Annotated[list[LineIn], Field(min_length=1, max_length=service.MAX_LINES)]


class OrderPatch(OrderFields):
    lines: Annotated[list[LineIn] | None, Field(default=None, max_length=service.MAX_LINES)] = None


class ReasonIn(BaseModel):
    model_config = {"extra": "forbid"}
    reason: Annotated[str, Field(min_length=1, max_length=1000)]


class BillIn(BaseModel):
    model_config = {"extra": "forbid"}
    bill_date: date
    quantities: Annotated[dict[uuid.UUID, Qty], Field(min_length=1, max_length=service.MAX_LINES)]
    note: Text = None


class CertifyIn(BaseModel):
    model_config = {"extra": "forbid"}
    note: Text = None
    quantities: dict[uuid.UUID, Qty] | None = None


def _clean(model: BaseModel) -> dict[str, Any]:
    data = model.model_dump(exclude_unset=True)
    if "lines" in data and data["lines"] is not None:
        data["lines"] = [dict(x) for x in data["lines"]]
    return data


# -- company side ----------------------------------------------------------------------------


@router.get("/service-orders/summary")
def summary(ctx: ViewCtx, project_id: uuid.UUID | None = None) -> dict[str, int]:
    return service.summary(ctx.db, project_id)


@router.get("/service-orders")
def orders(
    ctx: ViewCtx,
    status: str | None = None,
    vendor_org_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    return service.list_orders(
        ctx.db, status=status, vendor_org_id=vendor_org_id, project_id=project_id
    )


@router.post("/service-orders", status_code=201)
def create(body: OrderIn, ctx: CreateCtx) -> dict[str, Any]:
    """A draft service order directly to an approved vendor."""
    data = _clean(body)
    return _run(service.create_order, ctx.db, ctx.principal, **data)


# -- the company's standard TDS and retention (founder, S1 / S2) ----------------------------

StandardsCtx = Annotated[RequestContext, Depends(requires(CAP, "service_orders.standards"))]


class StandardsIn(BaseModel):
    model_config = {"extra": "forbid"}
    tds_section: Literal["194C_individual", "194C_company", "194J", "none"]
    retention_bp: Annotated[int, Field(ge=0, le=2500)]


@router.get("/service-orders/standards")
def get_standards(ctx: ViewCtx) -> dict[str, Any]:
    """The company's standard TDS and retention, and the TDS choices."""
    return standards.view(ctx.db)


@router.put("/service-orders/standards")
def put_standards(body: StandardsIn, ctx: StandardsCtx) -> dict[str, Any]:
    return standards.put(
        ctx.db, ctx.principal, tds_section=body.tds_section, retention_bp=body.retention_bp
    )


@router.get("/service-orders/{order_id}")
def order(order_id: uuid.UUID, ctx: ViewCtx) -> dict[str, Any]:
    view = service.order_view(ctx.db, order_id)
    waiting = [b["id"] for b in view["bills"] if b["status"] == "in_finance"]
    for bill_id in waiting:  # follow the payment approval
        finance.sync_finance(ctx.db, ctx.principal, bill_id)
    return service.order_view(ctx.db, order_id) if waiting else view


@router.get("/service-orders/{order_id}/document")
def document(order_id: uuid.UUID, ctx: ViewCtx) -> dict[str, Any]:
    """The order to print: no bills, with the vendor's registration and the approvals."""
    return service.document(ctx.db, ctx.principal, order_id)


@router.patch("/service-orders/{order_id}")
def change(order_id: uuid.UUID, body: OrderPatch, ctx: CreateCtx) -> dict[str, Any]:
    return _run(service.update_draft, ctx.db, ctx.principal, order_id, _clean(body))


@router.post("/service-orders/{order_id}/submit")
def submit(order_id: uuid.UUID, ctx: CreateCtx) -> dict[str, Any]:
    """Send the order to the order approval ladder."""
    return _run(service.submit, ctx.db, ctx.principal, order_id)


@router.post("/service-orders/{order_id}/release")
def release(order_id: uuid.UUID, ctx: CreateCtx) -> dict[str, Any]:
    return _run(service.release, ctx.db, ctx.principal, order_id)


@router.post("/service-orders/{order_id}/cancel")
def cancel(order_id: uuid.UUID, body: ReasonIn, ctx: CreateCtx) -> dict[str, Any]:
    return _run(service.cancel, ctx.db, ctx.principal, order_id, body.reason)


class AcceptedIn(BaseModel):
    model_config = {"extra": "forbid"}
    # how the contractor said yes, e.g. "confirmed on the phone by Mr Sharma"
    note: Annotated[str | None, Field(max_length=500)] = None


@router.post("/service-orders/{order_id}/accepted-for-vendor")
def accepted_for_vendor(order_id: uuid.UUID, body: AcceptedIn, ctx: CreateCtx) -> dict[str, Any]:
    """The contractor accepted outside the portal (telephone, e-mail): the company records it,
    so the work can be received at site. The order shows who recorded it."""
    return _run(service.accept_for_vendor, ctx.db, ctx.principal, order_id, body.note)


@router.post("/service-orders/{order_id}/complete")
def complete(order_id: uuid.UUID, ctx: CreateCtx) -> dict[str, Any]:
    return _run(service.mark_completed, ctx.db, ctx.principal, order_id)


class EquipmentIn(BaseModel):
    model_config = {"extra": "forbid"}
    name: Annotated[str, Field(min_length=2, max_length=120)]
    spec: Annotated[str | None, Field(max_length=200)] = None
    owner: Literal["contractor", "company"] = "contractor"
    qty: Annotated[int, Field(ge=1, le=1000)] = 1
    registration: Annotated[str | None, Field(max_length=40)] = None
    rate_paise: Annotated[int | None, Field(ge=0, le=10**13)] = None
    rate_unit: Annotated[str | None, Field(max_length=30)] = None
    from_date: date | None = None
    to_date: date | None = None


@router.post("/service-orders/{order_id}/equipment", status_code=201)
def add_equipment(order_id: uuid.UUID, body: EquipmentIn, ctx: CreateCtx) -> dict[str, Any]:
    return equipment.add(ctx.db, ctx.principal, order_id, body.model_dump())


@router.delete("/service-orders/{order_id}/equipment/{equipment_id}", status_code=204)
def remove_equipment(order_id: uuid.UUID, equipment_id: uuid.UUID, ctx: CreateCtx) -> None:
    equipment.remove(ctx.db, ctx.principal, order_id, equipment_id)


@router.post("/service-orders/{order_id}/ra-bills", status_code=201)
def company_bill(order_id: uuid.UUID, body: BillIn, ctx: CreateCtx) -> dict[str, Any]:
    """The company enters an RA bill for the vendor (e.g. received on paper)."""
    return _run(
        service.submit_bill,
        ctx.db,
        ctx.principal.org_id,
        ctx.principal.user_id,
        order_id,
        by_vendor=False,
        bill_date=body.bill_date,
        quantities=dict(body.quantities),
        note=body.note,
    )


@router.post("/service-orders/ra-bills/{bill_id}/certify")
def certify(bill_id: uuid.UUID, body: CertifyIn, ctx: CertifyCtx) -> dict[str, Any]:
    """Measurement checked; quantities may be corrected."""
    return _run(
        service.certify,
        ctx.db,
        ctx.principal,
        bill_id,
        note=body.note,
        quantities=dict(body.quantities) if body.quantities else None,
    )


@router.post("/service-orders/ra-bills/{bill_id}/approve")
def approve(bill_id: uuid.UUID, ctx: ApproveCtx) -> dict[str, Any]:
    return _run(service.approve_bill, ctx.db, ctx.principal, bill_id)


@router.post("/service-orders/ra-bills/{bill_id}/reject")
def reject(bill_id: uuid.UUID, body: ReasonIn, ctx: ContextDep) -> dict[str, Any]:
    """Whoever may certify (a submitted bill) or approve (a certified bill) may reject it."""
    from app.platform.entitlements.public import ensure_available

    if ctx.principal.org_kind is not OrgKind.BUYER:
        raise NotAvailable()
    ensure_available(ctx.db, ctx.principal.org_id, CAP)
    bill = service.bill_view(ctx.db, bill_id)
    needed = "service_orders.certify" if bill["status"] == "submitted" else "service_orders.approve"
    if needed not in ctx.principal.permissions:
        raise Forbidden()
    return _run(service.reject_bill, ctx.db, ctx.principal, bill_id, body.reason)


# -- part 2: invoice, finance review, payment, retention -------------------------------------


class InvoiceIn(BaseModel):
    model_config = {"extra": "forbid"}
    invoice_no: Annotated[str, Field(min_length=1, max_length=40)]
    invoice_date: date
    taxable_paise: Annotated[int, Field(gt=0, le=10**15)]
    gst_paise: Annotated[int, Field(ge=0, le=10**15)]


class VerifyIn(BaseModel):
    model_config = {"extra": "forbid"}
    note: Text = None


class PayIn(BaseModel):
    model_config = {"extra": "forbid"}
    paid_on: date
    mode: Mode
    utr: Annotated[str | None, Field(default=None, max_length=40)] = None


@router.post("/service-orders/ra-bills/{bill_id}/invoice")
def company_invoice(bill_id: uuid.UUID, body: InvoiceIn, ctx: CreateCtx) -> dict[str, Any]:
    """Record the contractor's tax invoice on its behalf (normally raised in the portal)."""
    return _run(
        finance.raise_invoice,
        ctx.db,
        ctx.principal.org_id,
        ctx.principal.user_id,
        bill_id,
        by_vendor=False,
        **body.model_dump(),
    )


@router.get("/service-orders/ra-bills/{bill_id}/checks")
def invoice_checks(bill_id: uuid.UUID, ctx: ViewCtx) -> list[dict[str, Any]]:
    """The finance review's verification checks."""
    return finance.checks(ctx.db, bill_id)


@router.post("/service-orders/ra-bills/{bill_id}/verify")
def verify(bill_id: uuid.UUID, body: VerifyIn, ctx: FinanceCtx) -> dict[str, Any]:
    """Accounts verifies the invoice; it is posted to the ledger and goes for payment
    approval. A failed check needs a comment to override (BR-502)."""
    return _run(finance.verify, ctx.db, ctx.principal, bill_id, body.note)


@router.post("/service-orders/ra-bills/{bill_id}/return")
def return_invoice(bill_id: uuid.UUID, body: ReasonIn, ctx: FinanceCtx) -> dict[str, Any]:
    return _run(finance.return_to_vendor, ctx.db, ctx.principal, bill_id, body.reason)


@router.post("/service-orders/ra-bills/{bill_id}/pay")
def pay(bill_id: uuid.UUID, body: PayIn, ctx: FinanceCtx) -> dict[str, Any]:
    """Pay & UTR: record the payment of a bill cleared by finance (never sent from here)."""
    return _run(finance.pay, ctx.db, ctx.principal, bill_id, **body.model_dump())


@router.post("/service-orders/{order_id}/retention/request")
def request_retention(order_id: uuid.UUID, ctx: FinanceCtx) -> dict[str, Any]:
    """After completion with every bill paid: the retention goes for payment approval."""
    return _run(finance.request_retention, ctx.db, ctx.principal, order_id)


@router.post("/service-orders/{order_id}/retention/release")
def release_retention(order_id: uuid.UUID, body: PayIn, ctx: FinanceCtx) -> dict[str, Any]:
    return _run(finance.release_retention, ctx.db, ctx.principal, order_id, **body.model_dump())


# -- vendor side -----------------------------------------------------------------------------


def _vendor(ctx: ContextDep) -> RequestContext:
    if ctx.principal.org_kind is not OrgKind.VENDOR:
        raise Forbidden()
    return ctx


VendorCtx = Annotated[RequestContext, Depends(_vendor)]


def _my_orders(db: Session) -> list[dict[str, Any]]:
    return [
        dict(r) for r in db.execute(text("SELECT * FROM service_orders_for_vendor()")).mappings()
    ]


def _as_company(ctx: RequestContext, order_id: uuid.UUID, fn: Callable[[uuid.UUID], Any]) -> Any:
    """Act on one of the vendor's own orders inside the company's records, then return to
    the vendor's own context. Only orders released to this vendor qualify."""
    mine = {o["id"]: o for o in _my_orders(ctx.db)}
    if order_id not in mine:
        raise NotAvailable()
    company = mine[order_id]["company_org_id"]
    set_tenant_context(
        ctx.db, org_id=company, org_kind=OrgKind.BUYER, user_id=ctx.principal.user_id
    )
    try:
        return fn(company)
    finally:
        set_tenant_context(
            ctx.db,
            org_id=ctx.principal.org_id,
            org_kind=OrgKind.VENDOR,
            user_id=ctx.principal.user_id,
        )


@router.get("/service-orders/me/orders")
def my_orders(ctx: VendorCtx) -> list[dict[str, Any]]:
    names = companies_of_vendor(ctx.db)
    return [{**o, "company_name": names.get(o["company_org_id"])} for o in _my_orders(ctx.db)]


VENDOR_HIDDEN = (
    "approval_request_id",
    "created_by",
    "released_by",
    "completed_by",
    "acknowledged_note",
)


@router.get("/service-orders/me/orders/{order_id}")
def my_order(order_id: uuid.UUID, ctx: VendorCtx) -> dict[str, Any]:
    view = _as_company(ctx, order_id, lambda _c: service.order_view(ctx.db, order_id))
    return {k: v for k, v in view.items() if k not in VENDOR_HIDDEN}


@router.post("/service-orders/me/orders/{order_id}/acknowledge")
def acknowledge(order_id: uuid.UUID, ctx: VendorCtx) -> dict[str, str]:
    def act(company: uuid.UUID) -> None:
        service.acknowledge(ctx.db, company, ctx.principal.user_id, order_id)

    try:
        _as_company(ctx, order_id, act)
    except service.InvalidOrder as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"status": "acknowledged"}


@router.post("/service-orders/me/orders/{order_id}/ra-bills", status_code=201)
def vendor_bill(order_id: uuid.UUID, body: BillIn, ctx: VendorCtx) -> dict[str, Any]:
    """The vendor submits an RA bill for the work done so far."""

    def act(company: uuid.UUID) -> dict[str, Any]:
        return _run(
            service.submit_bill,
            ctx.db,
            company,
            ctx.principal.user_id,
            order_id,
            by_vendor=True,
            bill_date=body.bill_date,
            quantities=dict(body.quantities),
            note=body.note,
        )

    result: dict[str, Any] = _as_company(ctx, order_id, act)
    return result


@router.post("/service-orders/me/orders/{order_id}/ra-bills/{bill_id}/invoice")
def vendor_invoice(
    order_id: uuid.UUID, bill_id: uuid.UUID, body: InvoiceIn, ctx: VendorCtx
) -> dict[str, Any]:
    """The vendor raises its tax invoice for a bill the Project Manager approved."""

    def act(company: uuid.UUID) -> dict[str, Any]:
        bill = service.bill_view(ctx.db, bill_id)
        if bill["order_id"] != order_id:
            raise NotAvailable()
        return _run(
            finance.raise_invoice,
            ctx.db,
            company,
            ctx.principal.user_id,
            bill_id,
            by_vendor=True,
            **body.model_dump(),
        )

    result: dict[str, Any] = _as_company(ctx, order_id, act)
    return result
