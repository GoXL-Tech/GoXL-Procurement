"""Receive Material (prototype screen "receiving"): expected deliveries, challans, GRNs and
the in-charge's confirmation."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.core.http import RequestContext
from app.modules.receiving import service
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


class ConfirmIn(BaseModel):
    model_config = {"extra": "forbid"}
    remarks: Annotated[str | None, Field(max_length=500)] = None


def _guard(fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return fn()
    except service.InvalidReceipt as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/summary")
def summary(ctx: Ctx) -> dict[str, Any]:
    return service.summary(ctx.db, ctx.principal)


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
