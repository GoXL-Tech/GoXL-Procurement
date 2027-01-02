"""Receive Material (prototype screen "receiving"): expected deliveries, challans, GRNs,
service GRNs, site purchases and the in-charge's confirmation."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.core.http import RequestContext
from app.modules.receiving import demand as _demand  # noqa: F401 - registers Inventory's source
from app.modules.receiving import files, queue, routing, service, service_grn, site_purchases
from app.modules.receiving.files import MAX_FILES
from app.platform.entitlements.public import requires

router = APIRouter(prefix="/receiving", tags=["receiving"])

Ctx = Annotated[RequestContext, Depends(requires(service.CAPABILITY))]
MAX_FILE_BYTES = 10 * 1024 * 1024


class GrnIn(BaseModel):
    model_config = {"extra": "forbid"}
    qty_received: Annotated[str, Field(max_length=30)]
    qty_rejected: Annotated[str, Field(max_length=30)] = "0"
    quality: Annotated[str, Field(max_length=30)] = "passed"
    received_on: date | None = None
    remarks: Annotated[str | None, Field(max_length=1000)] = None
    department_id: uuid.UUID | None = None  # needed when the project routes to department heads


class ConfirmIn(BaseModel):
    model_config = {"extra": "forbid"}
    remarks: Annotated[str | None, Field(max_length=500)] = None


def _guard(fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return fn()
    except service.InvalidReceipt as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/summary")
def summary(ctx: Ctx, project_id: uuid.UUID | None = None) -> dict[str, Any]:
    """The count boxes: deliveries, overdue, challans awaiting GRN, GRNs (material and
    service), site purchases and, for the in-charge, what awaits confirmation."""
    return queue.summary(ctx.db, ctx.principal, project_id)


@router.get("/deliveries")
def deliveries(ctx: Ctx) -> list[dict[str, Any]]:
    """Material deliveries: live orders with quantity still to come, overdue flagged."""
    return service.deliveries(ctx.db, ctx.principal)


@router.get("/orders/{po_id}/challans")
def challans(po_id: uuid.UUID, ctx: Ctx) -> list[dict[str, Any]]:
    return service.challans(ctx.db, ctx.principal, po_id)


@router.post("/orders/{po_id}/challans", status_code=201)
async def upload_challan(
    po_id: uuid.UUID,
    ctx: Ctx,
    challan_no: Annotated[str, Form(max_length=60)],
    challan_date: Annotated[date, Form()],
    qty: Annotated[str, Form(max_length=30)],
    store_id: Annotated[uuid.UUID, Form()],
    line_ref: Annotated[int, Form(ge=1)] = 1,
    vehicle_no: Annotated[str | None, Form(max_length=30)] = None,
    lr_no: Annotated[str | None, Form(max_length=60)] = None,
    remarks: Annotated[str | None, Form(max_length=500)] = None,
    file: Annotated[UploadFile | None, File()] = None,
) -> dict[str, Any]:
    """Upload the vendor's challan (photo or PDF optional). BR-403: a challan number already
    recorded for the PO is refused (409)."""
    upload = None
    if file is not None:
        data = await file.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise HTTPException(413, "the file is larger than 10 MB")
        upload = (file.filename or "challan", data)
    return _guard(
        lambda: service.record_challan(
            ctx.db,
            ctx.principal,
            po_id,
            line_ref=line_ref,
            challan_no=challan_no,
            challan_date=challan_date,
            qty=qty,
            store_id=store_id,
            vehicle_no=vehicle_no,
            lr_no=lr_no,
            remarks=remarks,
            file=upload,
        )
    )


@router.get("/challans/{challan_id}")
def challan(challan_id: uuid.UUID, ctx: Ctx) -> dict[str, Any]:
    return service.challan(ctx.db, ctx.principal, challan_id)


@router.get("/challans/{challan_id}/file")
def challan_file(challan_id: uuid.UUID, ctx: Ctx) -> dict[str, str]:
    """A short-lived link to open the challan's file (who may see the challan may open it)."""
    c = service.challan(ctx.db, ctx.principal, challan_id)
    doc = c.get("document_id")
    return files.challan_link(ctx.db, ctx.principal, uuid.UUID(doc) if doc else None)


@router.post("/challans/{challan_id}/grn", status_code=201)
def record_grn(challan_id: uuid.UUID, body: GrnIn, ctx: Ctx) -> dict[str, Any]:
    """Record the goods receipt against a challan; stock is updated with the accepted
    quantity (BR-405)."""
    return _guard(
        lambda: service.record_grn(
            ctx.db,
            ctx.principal,
            challan_id,
            qty_received=body.qty_received,
            qty_rejected=body.qty_rejected,
            quality=body.quality,
            received_on=body.received_on,
            remarks=body.remarks,
            department_id=body.department_id,
        )
    )


@router.get("/grns")
def grns(ctx: Ctx, awaiting_confirmation: bool = False) -> list[dict[str, Any]]:
    return service.grns(ctx.db, ctx.principal, awaiting_confirmation=awaiting_confirmation)


@router.get("/grns/{grn_id}")
def grn(grn_id: uuid.UUID, ctx: Ctx) -> dict[str, Any]:
    return service.grn(ctx.db, ctx.principal, grn_id)


@router.post("/grns/{grn_id}/confirm")
def confirm(grn_id: uuid.UUID, body: ConfirmIn, ctx: Ctx) -> dict[str, Any]:
    return service.confirm(ctx.db, ctx.principal, grn_id, remarks=body.remarks)


# -- part 2: service GRN, site purchases, the in-charge's queue -------------------------------


async def _files(files: list[UploadFile] | None) -> list[tuple[str, bytes]]:
    out = []
    for f in files or []:
        if not f.filename:
            continue
        data = await f.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise HTTPException(413, "a file is larger than 10 MB")
        out.append((f.filename, data))
    if len(out) > MAX_FILES:
        raise HTTPException(422, f"attach at most {MAX_FILES} files")
    return out


@router.get("/service-orders")
def service_orders(ctx: Ctx) -> dict[str, Any]:
    """Tab "Service GRN": service orders awaiting work receipt (acknowledged by the
    contractor). `available` is false when the company does not have Service Orders."""
    return service_grn.orders(ctx.db, ctx.principal)


@router.post("/service-orders/{order_id}/service-grns", status_code=201)
async def record_service_grn(
    order_id: uuid.UUID,
    ctx: Ctx,
    lines: Annotated[str, Form(max_length=20000)],
    received_on: Annotated[date | None, Form()] = None,
    measurement_ref: Annotated[str | None, Form(max_length=100)] = None,
    work_area: Annotated[str | None, Form(max_length=200)] = None,
    contractor_rep: Annotated[str | None, Form(max_length=120)] = None,
    remarks: Annotated[str | None, Form(max_length=1000)] = None,
    department_id: Annotated[uuid.UUID | None, Form()] = None,
    files: Annotated[list[UploadFile] | None, File()] = None,
) -> dict[str, Any]:
    """Record the work executed and accepted at site. `lines` is a JSON object of order
    line id -> quantity accepted in this entry; each at most the line's balance."""
    try:
        raw = json.loads(lines)
        qty = {uuid.UUID(str(k)): v for k, v in dict(raw).items()}
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "lines must be an object of order line id to quantity") from exc
    upload = await _files(files)
    return _guard(
        lambda: service_grn.record_service_grn(
            ctx.db,
            ctx.principal,
            order_id,
            lines=qty,
            received_on=received_on,
            measurement_ref=measurement_ref,
            work_area=work_area,
            contractor_rep=contractor_rep,
            remarks=remarks,
            files=upload,
            department_id=department_id,
        )
    )


@router.get("/service-grns")
def service_grns(ctx: Ctx, awaiting_confirmation: bool = False) -> list[dict[str, Any]]:
    return service_grn.service_grns(
        ctx.db, ctx.principal, awaiting_confirmation=awaiting_confirmation
    )


@router.get("/service-grns/{grn_id}")
def get_service_grn(grn_id: uuid.UUID, ctx: Ctx) -> dict[str, Any]:
    return service_grn.service_grn(ctx.db, ctx.principal, grn_id)


@router.get("/service-grns/{grn_id}/files/{document_id}")
def service_grn_file(grn_id: uuid.UUID, document_id: uuid.UUID, ctx: Ctx) -> dict[str, str]:
    """A short-lived link to open a file of the service GRN (the measurement sheet)."""
    service_grn.service_grn(ctx.db, ctx.principal, grn_id)  # may this person see it?
    return files.link(ctx.db, ctx.principal, service_grn.KIND, grn_id, document_id)


@router.post("/service-grns/{grn_id}/confirm")
def confirm_service_grn(grn_id: uuid.UUID, body: ConfirmIn, ctx: Ctx) -> dict[str, Any]:
    return service_grn.confirm(ctx.db, ctx.principal, grn_id, remarks=body.remarks)


@router.post("/site-purchases", status_code=201)
async def record_site_purchase(
    ctx: Ctx,
    project_id: Annotated[uuid.UUID, Form()],
    store_id: Annotated[uuid.UUID, Form()],
    vendor_org_id: Annotated[uuid.UUID, Form()],
    challan_no: Annotated[str, Form(max_length=60)],
    challan_date: Annotated[date, Form()],
    qty: Annotated[str, Form(max_length=30)],
    taxable_paise: Annotated[int, Form(gt=0)],
    gst_bp: Annotated[int, Form()] = 1800,
    description: Annotated[str | None, Form(max_length=300)] = None,
    uom: Annotated[str | None, Form(max_length=16)] = None,
    material_item_id: Annotated[uuid.UUID | None, Form()] = None,
    department: Annotated[str | None, Form(max_length=80)] = None,
    department_id: Annotated[uuid.UUID | None, Form()] = None,
    bill_no: Annotated[str | None, Form(max_length=40)] = None,
    bill_date: Annotated[date | None, Form()] = None,
    challan_files: Annotated[list[UploadFile] | None, File()] = None,
    invoice_files: Annotated[list[UploadFile] | None, File()] = None,
) -> dict[str, Any]:
    """Record a site challan and the vendor's bill together (up to Rs 50,000 with GST,
    BR-406). The bill goes to Bills & Payables for Accounts; leave `bill_no` blank while the
    bill is awaited."""
    challans = await _files(challan_files)
    invoices = await _files(invoice_files)
    return _guard(
        lambda: site_purchases.record_site_purchase(
            ctx.db,
            ctx.principal,
            project_id=project_id,
            store_id=store_id,
            vendor_org_id=vendor_org_id,
            challan_no=challan_no,
            challan_date=challan_date,
            description=description,
            qty=qty,
            uom=uom,
            taxable_paise=taxable_paise,
            gst_bp=gst_bp,
            bill_no=bill_no,
            bill_date=bill_date,
            department=department,
            department_id=department_id,
            material_item_id=material_item_id,
            challan_files=challans,
            invoice_files=invoices,
        )
    )


@router.get("/site-purchases")
def list_site_purchases(ctx: Ctx, awaiting_confirmation: bool = False) -> list[dict[str, Any]]:
    return site_purchases.site_purchases(
        ctx.db, ctx.principal, awaiting_confirmation=awaiting_confirmation
    )


@router.get("/site-purchases/{purchase_id}")
def get_site_purchase(purchase_id: uuid.UUID, ctx: Ctx) -> dict[str, Any]:
    return site_purchases.site_purchase(ctx.db, ctx.principal, purchase_id)


@router.get("/site-purchases/{purchase_id}/files/{document_id}")
def site_purchase_file(purchase_id: uuid.UUID, document_id: uuid.UUID, ctx: Ctx) -> dict[str, str]:
    """A short-lived link to open a file of the site purchase (its challan or bill)."""
    site_purchases.site_purchase(ctx.db, ctx.principal, purchase_id)  # may this person see it?
    return files.link(ctx.db, ctx.principal, site_purchases.KIND, purchase_id, document_id)


@router.post("/site-purchases/{purchase_id}/confirm")
def confirm_site_purchase(purchase_id: uuid.UUID, body: ConfirmIn, ctx: Ctx) -> dict[str, Any]:
    return site_purchases.confirm(ctx.db, ctx.principal, purchase_id, remarks=body.remarks)


@router.get("/confirmations")
def confirmations(ctx: Ctx) -> list[dict[str, Any]]:
    """Tab "For in-charge confirmation": material GRNs, service GRNs and site purchases
    not yet confirmed that this person may confirm (receiving.confirm, or the department
    head on a project that routes to department heads, R-1)."""
    if not routing.heads_any(ctx.db, ctx.principal):
        service._require(ctx.principal, service.CONFIRM)
    return queue.confirmations(ctx.db, ctx.principal)


# -- who confirms, per project (founder, R-1) ------------------------------------------------


class RouteIn(BaseModel):
    model_config = {"extra": "forbid"}
    mode: Literal["department_head", "any_confirmer"]


@router.get("/projects/{project_id}/confirmation")
def confirm_route(project_id: uuid.UUID, ctx: Ctx) -> dict[str, Any]:
    """Who confirms this project's receipts, and its departments with their heads."""
    return routing.view(ctx.db, ctx.principal, project_id)


@router.put("/projects/{project_id}/confirmation")
def set_confirm_route(project_id: uuid.UUID, body: RouteIn, ctx: Ctx) -> dict[str, Any]:
    """The project's Project Manager or the Super Admin chooses."""
    return routing.set_mode(ctx.db, ctx.principal, project_id, body.mode)
