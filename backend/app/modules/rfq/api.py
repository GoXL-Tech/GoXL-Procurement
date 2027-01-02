"""RFQ Management (screen 13): the queue, the RFQs, and sending them out."""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.modules.rfq import reminders as _reminders  # noqa: F401 - registers the source
from app.modules.rfq import service
from app.platform.entitlements.public import requires

router = APIRouter(prefix="/rfq", tags=["rfq"])

Status = Literal["draft", "pending_release", "open", "closed", "cancelled"]
SendVia = Literal["portal", "email", "both"]
Licensed = Depends(requires(service.CAPABILITY))


def _buyer(ctx: ContextDep) -> RequestContext:
    if ctx.principal.org_kind is not OrgKind.BUYER:
        raise Forbidden()
    return ctx


def _viewer(ctx: Annotated[RequestContext, Depends(_buyer)]) -> RequestContext:
    if not {"rfq.view", "rfq.view_all", "rfq.create", "rfq.release"} & set(
        ctx.principal.permissions
    ):
        raise Forbidden()
    return ctx


def _creator(ctx: Annotated[RequestContext, Depends(_buyer)]) -> RequestContext:
    if not {"rfq.create", "rfq.release"} & set(ctx.principal.permissions):
        raise Forbidden()
    return ctx


ViewerCtx = Annotated[RequestContext, Depends(_viewer)]
CreatorCtx = Annotated[RequestContext, Depends(_creator)]


class NewRfq(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requisition_id: uuid.UUID
    vendor_org_ids: list[uuid.UUID] = Field(min_length=2, max_length=50)
    quotation_deadline: dt.date | None = None
    send_via: SendVia = "portal"
    commercial_terms: str | None = Field(default=None, max_length=4000)


class NewPackage(BaseModel):
    """Several approved requisitions of one project, to the same vendors."""

    model_config = ConfigDict(extra="forbid")

    requisition_ids: list[uuid.UUID] = Field(min_length=2, max_length=service.MAX_TOGETHER)
    vendor_org_ids: list[uuid.UUID] = Field(min_length=2, max_length=50)
    quotation_deadline: dt.date | None = None
    send_via: SendVia = "portal"
    commercial_terms: str | None = Field(default=None, max_length=4000)


class BulkSite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID
    store_id: uuid.UUID | None = None
    quantity: Decimal = Field(gt=0, max_digits=14, decimal_places=3)


class NewBulkRfq(BaseModel):
    """One rate from one vendor on a large quantity, called off by sites until a date."""

    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID  # whose tender and CAPEX rates the quotes are compared with
    item_id: uuid.UUID
    quantity: Decimal = Field(gt=0, max_digits=14, decimal_places=3)
    valid_till: dt.date
    call_off_notice_days: int = Field(default=0, ge=0, le=365)
    min_call_off_qty: Decimal = Field(default=Decimal(1), gt=0, max_digits=14, decimal_places=3)
    terms: str | None = Field(default=None, max_length=2000)
    allocations: list[BulkSite] = Field(default_factory=list, max_length=100)
    vendor_org_ids: list[uuid.UUID] = Field(min_length=2, max_length=50)
    quotation_deadline: dt.date | None = None
    send_via: SendVia = "portal"
    commercial_terms: str | None = Field(default=None, max_length=1000)


class Vendors(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vendor_org_ids: list[uuid.UUID] = Field(min_length=2, max_length=50)


class Release(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quotation_deadline: dt.date | None = None


class Reason(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)


class Close(Reason):
    whole_package: bool = False


@router.get("/counts", dependencies=[Licensed])
def counts(ctx: ViewerCtx, project_id: uuid.UUID | None = None) -> dict[str, int]:
    """The four count boxes: awaiting RFQ, open, pending release, closed."""
    return service.counts(ctx.db, ctx.principal, project_id=project_id)


@router.get("/queue", dependencies=[Licensed])
def requisition_queue(ctx: ViewerCtx, project_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    """The "Requisition queue" tab: approved requisitions with no live RFQ yet."""
    return service.queue(ctx.db, ctx.principal, project_id=project_id)


@router.get("/suggested-vendors/{requisition_id}", dependencies=[Licensed])
def suggested_vendors(requisition_id: uuid.UUID, ctx: ViewerCtx) -> list[dict[str, Any]]:
    """Approved vendors that could quote, with the reason each one matched."""
    return service.suggest_vendors(ctx.db, ctx.principal, requisition_id)


@router.get("", dependencies=[Licensed])
def list_rfqs(
    ctx: ViewerCtx,
    project_id: Annotated[uuid.UUID | None, Query()] = None,
    status: Annotated[Status | None, Query()] = None,
) -> list[dict[str, Any]]:
    rows = service.listing(ctx.db, ctx.principal, project_id=project_id, status=status)
    return service.with_answers(ctx.db, rows)


@router.post("", status_code=201, dependencies=[Licensed])
def create_rfq(body: NewRfq, ctx: CreatorCtx) -> dict[str, Any]:
    return service.create(ctx.db, ctx.principal, **body.model_dump())


@router.post("/package", status_code=201, dependencies=[Licensed])
def create_rfq_package(body: NewPackage, ctx: CreatorCtx) -> list[dict[str, Any]]:
    """One RFQ for each requisition, sent out together and quoted on one form."""
    return service.create_package(ctx.db, ctx.principal, **body.model_dump())


@router.post("/bulk", status_code=201, dependencies=[Licensed])
def create_bulk_rfq(body: NewBulkRfq, ctx: CreatorCtx) -> dict[str, Any]:
    """Ask vendors for a bulk rate. Its approved award becomes a bulk order (needs the
    Bulk Orders & Call-offs licence)."""
    return service.create_bulk(ctx.db, ctx.principal, **body.model_dump())


@router.get("/suggested-vendors", dependencies=[Licensed])
def suggested_vendors_for_project(project_id: uuid.UUID, ctx: ViewerCtx) -> list[dict[str, Any]]:
    """The suggested vendors for a bulk RFQ, which has no requisition."""
    return service.suggest_for_project(ctx.db, ctx.principal, project_id)


@router.get("/{rfq_id}", dependencies=[Licensed])
def read_rfq(rfq_id: uuid.UUID, ctx: ViewerCtx) -> dict[str, Any]:
    return service.get(ctx.db, ctx.principal, rfq_id)


@router.put("/{rfq_id}/vendors", dependencies=[Licensed])
def put_vendors(rfq_id: uuid.UUID, body: Vendors, ctx: CreatorCtx) -> dict[str, Any]:
    return service.set_vendors(ctx.db, ctx.principal, rfq_id, body.vendor_org_ids)


@router.post("/{rfq_id}/submit", dependencies=[Licensed])
def submit_for_release(rfq_id: uuid.UUID, ctx: CreatorCtx) -> dict[str, Any]:
    """An Officer hands it to a Manager to release."""
    return service.submit_for_release(ctx.db, ctx.principal, rfq_id)


@router.post("/{rfq_id}/release", dependencies=[Licensed])
def release_rfq(rfq_id: uuid.UUID, body: Release, ctx: CreatorCtx) -> dict[str, Any]:
    """Send it to the vendors. A Manager may; an Officer may not."""
    return service.release(
        ctx.db, ctx.principal, rfq_id, quotation_deadline=body.quotation_deadline
    )


@router.post("/{rfq_id}/remind", dependencies=[Licensed])
def remind_vendors(rfq_id: uuid.UUID, ctx: CreatorCtx) -> dict[str, Any]:
    return service.remind(ctx.db, ctx.principal, rfq_id)


@router.post("/{rfq_id}/close", dependencies=[Licensed])
def close_rfq(rfq_id: uuid.UUID, body: Close, ctx: CreatorCtx) -> dict[str, Any]:
    return service.close(ctx.db, ctx.principal, rfq_id, **body.model_dump())
