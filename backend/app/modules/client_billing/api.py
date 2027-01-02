"""Work Done & Client Billing: measure, bill, upload a bill, and what the client did with it."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from app.core.errors import Conflict, Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.core.sheets import xlsx_reply
from app.modules.client_billing import service
from app.platform.documents.public import download_link
from app.platform.entitlements.public import requires

router = APIRouter(
    prefix="/client-billing",
    tags=["client-billing"],
    dependencies=[Depends(requires(service.CAPABILITY))],
)
MAX_UPLOAD = 20 * 1024 * 1024
Paise = Annotated[int, Field(ge=0, le=10**15)]
Quantity = Annotated[Decimal, Field(ge=0, max_digits=15, decimal_places=3)]


def _needs(permission: str) -> Any:
    def dependency(ctx: ContextDep) -> RequestContext:
        if ctx.principal.org_kind is not OrgKind.BUYER:
            raise Forbidden()
        if permission not in ctx.principal.permissions:
            raise Forbidden()
        return ctx

    return dependency


ViewCtx = Annotated[RequestContext, Depends(_needs("client_billing.view"))]
ManageCtx = Annotated[RequestContext, Depends(_needs("client_billing.manage"))]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Done(Body):
    line_id: uuid.UUID
    done: Quantity


class WorkIn(Body):
    lines: list[Done] = Field(min_length=1, max_length=5000)


class BillIn(Body):
    bill_date: dt.date


class StatusIn(Body):
    status: Literal["submitted", "certified", "paid"]
    certified_paise: Paise | None = None


_Chosen = TypeAdapter(dict[int, uuid.UUID | None])


def _chosen(text: str) -> dict[int, str | None]:
    """The BOQ lines a person picked, as {row of the file: line id, or null for an extra}."""
    try:
        found = _Chosen.validate_python(json.loads(text))
    except (ValueError, ValidationError) as exc:
        raise Conflict("the chosen BOQ lines could not be read") from exc
    return {row: str(line) if line else None for row, line in found.items()}


async def _read(file: UploadFile) -> bytes:
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise Conflict("the file is larger than 20 MB")
    return data


@router.get("/projects/{project_id}")
def overview(project_id: uuid.UUID, ctx: ViewCtx) -> dict[str, Any]:
    return service.overview(ctx.db, ctx.principal, project_id)


@router.put("/projects/{project_id}/work")
def measure(project_id: uuid.UUID, body: WorkIn, ctx: ManageCtx) -> dict[str, Any]:
    rows = [(line.line_id, line.done) for line in body.lines]
    return service.measure(ctx.db, ctx.principal, project_id, rows)


@router.post("/projects/{project_id}/bills", status_code=201)
def raise_bill(project_id: uuid.UUID, body: BillIn, ctx: ManageCtx) -> dict[str, Any]:
    return service.raise_bill(ctx.db, ctx.principal, project_id, bill_date=body.bill_date)


@router.post("/projects/{project_id}/bills/read")
async def read_bill(
    project_id: uuid.UUID,
    ctx: ManageCtx,
    file: Annotated[UploadFile, File()],
    chosen: Annotated[str, Form(max_length=500_000)] = "{}",
) -> dict[str, Any]:
    return service.read_bill(
        ctx.db,
        ctx.principal,
        project_id,
        filename=file.filename or "bill",
        data=await _read(file),
        chosen=_chosen(chosen),
    )


@router.post("/projects/{project_id}/bills/upload", status_code=201)
async def record_bill(
    project_id: uuid.UUID,
    ctx: ManageCtx,
    file: Annotated[UploadFile, File()],
    bill_number: Annotated[str, Form(min_length=1, max_length=60)],
    bill_date: Annotated[dt.date, Form()],
    value_paise: Annotated[int | None, Form(gt=0, le=10**15)] = None,
    chosen: Annotated[str, Form(max_length=500_000)] = "{}",
) -> dict[str, Any]:
    if not bill_number.strip():
        raise Conflict("enter your bill number")
    return service.record_bill(
        ctx.db,
        ctx.principal,
        project_id,
        filename=file.filename or "bill",
        data=await _read(file),
        chosen=_chosen(chosen),
        bill_number=bill_number,
        bill_date=bill_date,
        value_paise=value_paise,
    )


@router.get("/projects/{project_id}/format.xlsx")
def bill_format(project_id: uuid.UUID, ctx: ViewCtx) -> Response:
    return xlsx_reply(*service.sheet(ctx.db, ctx.principal, project_id))


@router.get("/bills/{bill_id}")
def bill(bill_id: uuid.UUID, ctx: ViewCtx) -> dict[str, Any]:
    return service.one(ctx.db, ctx.principal, bill_id)


@router.post("/bills/{bill_id}/status")
def set_status(bill_id: uuid.UUID, body: StatusIn, ctx: ManageCtx) -> dict[str, Any]:
    return service.set_status(
        ctx.db,
        ctx.principal,
        bill_id,
        status=body.status,
        certified_paise=body.certified_paise,
    )


@router.delete("/bills/{bill_id}", status_code=204)
def remove(bill_id: uuid.UUID, ctx: ManageCtx) -> None:
    service.remove(ctx.db, ctx.principal, bill_id)


@router.get("/bills/{bill_id}/file")
def bill_file(bill_id: uuid.UUID, ctx: ViewCtx) -> dict[str, Any]:
    found = service.one(ctx.db, ctx.principal, bill_id)
    if found["document_id"] is None:
        raise Conflict("this bill was made here and has no file")
    return {
        "url": download_link(
            ctx.db,
            uuid.UUID(found["document_id"]),
            owner_module=service.MODULE,
            principal=ctx.principal,
        )
    }
