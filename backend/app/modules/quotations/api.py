"""Quotations: the vendor's quote form (screen 14b) and the comparative statement (15)."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.core.sheets import xlsx_reply

# Importing `events` here is what registers the relay handler: the module registry imports
# `api` at start-up, and nothing else would pull `events` in.
from app.modules.quotations import events as _events  # noqa: F401
from app.modules.quotations import questions, service
from app.platform.entitlements.public import requires

router = APIRouter(prefix="/quotations", tags=["quotations"])

Compliance = Literal["compliant", "deviation", "non_compliant"]
Licensed = Depends(requires(service.CAPABILITY))


def _buyer(ctx: ContextDep) -> RequestContext:
    if ctx.principal.org_kind is not OrgKind.BUYER:
        raise Forbidden()
    return ctx


def _viewer(ctx: Annotated[RequestContext, Depends(_buyer)]) -> RequestContext:
    if not {"quotations.view", "quotations.view_all", "quotations.award"} & set(
        ctx.principal.permissions
    ):
        raise Forbidden()
    return ctx


def _vendor(ctx: ContextDep) -> RequestContext:
    if ctx.principal.org_kind is not OrgKind.VENDOR:
        raise Forbidden()
    return ctx


ViewerDep = Annotated[RequestContext, Depends(_viewer)]
BuyerDep = Annotated[RequestContext, Depends(_buyer)]
VendorDep = Annotated[RequestContext, Depends(_vendor)]


class QuoteIn(BaseModel):
    """What a vendor offers. The quantity is not here: it comes from the RFQ."""

    model_config = ConfigDict(extra="forbid")

    basic_rate_paise: int = Field(ge=0)
    gst_bp: int = Field(ge=0, le=10_000)
    delivery_days: int = Field(ge=0, le=3650)
    validity_days: int = Field(ge=1, le=3650)
    technical_compliance: Compliance
    freight_paise: int = Field(default=0, ge=0)
    other_charges_paise: int = Field(default=0, ge=0)
    advance_bp: int = Field(default=0, ge=0, le=10_000)
    credit_days: int = Field(default=0, ge=0, le=3650)
    make_brand: str | None = Field(default=None, max_length=200)
    remarks: str | None = Field(default=None, max_length=2000)


class LineIn(BaseModel):
    """One item of a package: its own rate, tax and make."""

    model_config = ConfigDict(extra="forbid")

    rfq_id: uuid.UUID
    basic_rate_paise: int = Field(gt=0)
    gst_bp: int = Field(ge=0, le=10_000)
    make_brand: str | None = Field(default=None, max_length=200)


class PackageQuoteIn(BaseModel):
    """One vendor's rates for items asked for together. The terms are for all of them."""

    model_config = ConfigDict(extra="forbid")

    lines: list[LineIn] = Field(min_length=1, max_length=50)
    delivery_days: int = Field(ge=0, le=3650)
    validity_days: int = Field(ge=1, le=3650)
    technical_compliance: Compliance
    freight_paise: int = Field(default=0, ge=0)
    other_charges_paise: int = Field(default=0, ge=0)
    advance_bp: int = Field(default=0, ge=0, le=10_000)
    credit_days: int = Field(default=0, ge=0, le=3650)
    remarks: str | None = Field(default=None, max_length=2000)


class Reasons(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=1000)
    below_min_quotes_reason: str | None = Field(default=None, max_length=1000)
    exception_reason: str | None = Field(default=None, max_length=1000)


class QuestionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quotation_id: uuid.UUID
    question: str = Field(min_length=3, max_length=1000)


class AnswerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str = Field(min_length=1, max_length=2000)


class AwardIn(Reasons):
    quotation_id: uuid.UUID


class PackageAwardIn(Reasons):
    picks: dict[uuid.UUID, uuid.UUID] = Field(min_length=1, max_length=50)  # RFQ -> quotation


# -- the vendor's side ------------------------------------------------------------------------


# The two vendor routes are not capability-gated, as on the vendor's side of Vendor
# Management and the Vendor Portal. A capability is checked against the *caller's*
# organisation, a vendor holds no entitlements of its own, and the buying company's
# entitlement rows are not readable from a vendor tenant session. A company that licensed
# RFQ Management but not this module can therefore still receive quotes; they sit in its
# table unread until it licenses the module, and nothing is disclosed to anyone.


@router.post("/rfqs/{rfq_id}/quote", status_code=201)
def submit_quote(rfq_id: uuid.UUID, body: QuoteIn, ctx: VendorDep) -> dict[str, Any]:
    """Place this vendor's one quote. Sealed once placed (BR-304)."""
    return service.submit(ctx.db, ctx.principal, rfq_id, **body.model_dump())


@router.post("/package/quote", status_code=201)
def submit_package_quote(body: PackageQuoteIn, ctx: VendorDep) -> list[dict[str, Any]]:
    """Rates for several items asked for together, on one form."""
    values = body.model_dump()
    return service.submit_package(ctx.db, ctx.principal, values.pop("lines"), **values)


@router.get("/mine")
def my_quotes(ctx: VendorDep) -> list[dict[str, Any]]:
    return service.quotes_for_vendor(ctx.db)


# -- the buyer's side -------------------------------------------------------------------------


@router.get("/rfqs", dependencies=[Licensed])
def to_compare(ctx: ViewerDep) -> list[dict[str, Any]]:
    """The RFQs sent out that this person may compare. It needs no RFQ right of its own:
    engineers compare the quotes but do not work on the RFQ (role-screen-access.md)."""
    return service.to_compare(ctx.db, ctx.principal)


@router.get("/rfqs/{rfq_id}/comparison", dependencies=[Licensed])
def comparison(rfq_id: uuid.UUID, ctx: ViewerDep) -> dict[str, Any]:
    """The comparative statement for one RFQ."""
    return service.comparison(ctx.db, ctx.principal, rfq_id)


@router.get("/rfqs/{rfq_id}/comparison.xlsx", dependencies=[Licensed])
def comparison_sheet(rfq_id: uuid.UUID, ctx: ViewerDep) -> Response:
    return xlsx_reply(*service.statement_sheet(ctx.db, ctx.principal, rfq_id))


@router.post("/rfqs/{rfq_id}/questions", status_code=201, dependencies=[Licensed])
def ask_vendor(rfq_id: uuid.UUID, body: QuestionIn, ctx: BuyerDep) -> dict[str, Any]:
    """Ask a vendor to clear up something in its quote before the award."""
    return service.ask_vendor(ctx.db, ctx.principal, rfq_id, body.quotation_id, body.question)


@router.get("/questions/mine")
def my_questions(ctx: VendorDep) -> list[dict[str, Any]]:
    """What companies asked this vendor about its quotes."""
    return questions.for_vendor(ctx.db)


@router.post("/questions/{question_id}/answer")
def answer_question(question_id: uuid.UUID, body: AnswerIn, ctx: VendorDep) -> dict[str, Any]:
    return questions.answer(ctx.db, question_id, body.answer)


@router.get("/rfqs/{rfq_id}/package", dependencies=[Licensed])
def package(rfq_id: uuid.UUID, ctx: ViewerDep) -> dict[str, Any]:
    """Everything sent out with this RFQ, item by item and vendor by vendor."""
    return service.package(ctx.db, ctx.principal, rfq_id)


@router.post("/package/award", status_code=201, dependencies=[Licensed])
def award_package(body: PackageAwardIn, ctx: BuyerDep) -> list[dict[str, Any]]:
    """Choose a quote for several items at once: one approval, and an order for each."""
    values = body.model_dump()
    return service.award_package(ctx.db, ctx.principal, values.pop("picks"), **values)


@router.post("/rfqs/{rfq_id}/comparison/advice", dependencies=[Licensed])
def comparison_advice(rfq_id: uuid.UUID, ctx: ViewerDep) -> dict[str, Any]:
    """What is worth weighing in the statement, in words by AI. It chooses nobody."""
    return service.advice(ctx.db, ctx.principal, rfq_id)


@router.get("/rfqs/{rfq_id}/award", dependencies=[Licensed])
def award_of(rfq_id: uuid.UUID, ctx: ViewerDep) -> dict[str, Any] | None:
    return service.award_of(ctx.db, ctx.principal, rfq_id)


@router.post("/rfqs/{rfq_id}/award", status_code=201, dependencies=[Licensed])
def award(rfq_id: uuid.UUID, body: AwardIn, ctx: BuyerDep) -> dict[str, Any]:
    """Choose the vendor and send the award up the `order` approval ladder."""
    return service.award(
        ctx.db,
        ctx.principal,
        rfq_id,
        body.quotation_id,
        reason=body.reason,
        below_min_quotes_reason=body.below_min_quotes_reason,
        exception_reason=body.exception_reason,
    )
