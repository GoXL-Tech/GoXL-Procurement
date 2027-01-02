"""Negotiation & Reverse Auction screen (prototype `p-negotiation`), and the vendor's
"Negotiation requests" / "Submit revised rate" in the portal."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.errors import Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.modules.negotiation import jobs as _jobs  # noqa: F401  (registers the timed job)
from app.modules.negotiation import service
from app.platform.entitlements.public import requires

router = APIRouter(prefix="/negotiations", tags=["negotiation"])
CAP = service.CAPABILITY
ViewCtx = Annotated[RequestContext, Depends(requires(CAP, service.VIEW))]
ProposeCtx = Annotated[RequestContext, Depends(requires(CAP, service.PROPOSE))]
TechnicalCtx = Annotated[RequestContext, Depends(requires(CAP, service.TECHNICAL))]
CommercialCtx = Annotated[RequestContext, Depends(requires(CAP, service.COMMERCIAL))]
RunCtx = Annotated[RequestContext, Depends(requires(CAP, service.RUN))]
SettingsCtx = Annotated[RequestContext, Depends(requires(CAP, service.SETTINGS))]
Paise = Annotated[int, Field(gt=0, le=10**13)]
Remarks = Annotated[str | None, Field(max_length=1000)]


def _vendor(ctx: ContextDep) -> RequestContext:
    if ctx.principal.org_kind is not OrgKind.VENDOR:
        raise Forbidden()
    return ctx


VendorCtx = Annotated[RequestContext, Depends(_vendor)]


class ProposeIn(BaseModel):
    model_config = {"extra": "forbid"}
    rfq_id: uuid.UUID
    vendor_org_ids: Annotated[list[uuid.UUID], Field(min_length=2, max_length=50)]


class RoundIn(BaseModel):
    model_config = {"extra": "forbid"}
    kind: Literal["sealed", "auction"]
    deadline_hours: Literal[1, 24, 48, 72] = 24
    vendor_org_ids: Annotated[list[uuid.UUID], Field(min_length=2, max_length=50)]
    target_note: Remarks = None


class FinaliseIn(BaseModel):
    model_config = {"extra": "forbid"}
    vendor_org_id: uuid.UUID
    basic_rate_paise: Paise | None = None
    remarks: Remarks = None


class CancelIn(BaseModel):
    model_config = {"extra": "forbid"}
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class SettingsIn(BaseModel):
    """The company's auction rules (founder questions in negotiation.md). A rule left out
    keeps its present value."""

    model_config = {"extra": "forbid"}
    min_drop_bp: Annotated[int, Field(ge=0, le=5000)] | None = None
    extend_minutes: Annotated[int, Field(ge=0, le=60)] | None = None
    extend_window_minutes: Annotated[int, Field(ge=0, le=60)] | None = None
    vendor_sees: Literal["rank", "rank_and_lowest", "nothing"] | None = None
    max_rounds: Annotated[int, Field(ge=0, le=20)] | None = None
    simple_skips_approvals: bool | None = None
    target_visible_to: Literal["propose_or_run", "run_only", "all_viewers"] | None = None
    confirm_drop_bp: Annotated[int, Field(ge=0, le=9000)] | None = None
    tie_rule: Literal["first_reached", "shared"] | None = None


class BidIn(BaseModel):
    model_config = {"extra": "forbid"}
    basic_rate_paise: Paise
    remarks: Annotated[str | None, Field(max_length=500)] = None
    # a bid further below the current rate than the company's rule is asked about again
    confirm_big_drop: bool = False


# -- the vendor's side (before /{negotiation_id} so "me" is never read as an id) ------------


@router.get("/me/requests")
def my_requests(ctx: VendorCtx) -> dict[str, Any]:
    """Rounds this vendor was invited to; `awaiting_my_bid` is the dashboard's count."""
    return service.requests_for_vendor(ctx.db, ctx.principal)


@router.post("/me/rounds/{round_id}/bid")
def bid(round_id: uuid.UUID, body: BidIn, ctx: VendorCtx) -> dict[str, Any]:
    """ "Submit revised rate": lower than the vendor's current rate. Sending the same bid
    again (a retry after a lost reply) answers with `already_received` and stores nothing."""
    return service.submit_bid(
        ctx.db,
        ctx.principal,
        round_id,
        basic_rate_paise=body.basic_rate_paise,
        remarks=body.remarks,
        confirm_big_drop=body.confirm_big_drop,
    )


# -- the buying company ----------------------------------------------------------------------


@router.get("/settings")
def get_settings(ctx: ViewCtx) -> dict[str, Any]:
    return service.settings(ctx.db)


@router.put("/settings")
def put_settings(body: SettingsIn, ctx: SettingsCtx) -> dict[str, Any]:
    return service.set_settings(ctx.db, ctx.principal, **body.model_dump())


@router.get("")
def negotiations(
    ctx: ViewCtx,
    status: Literal["shortlist_pending", "open", "finalised", "cancelled"] | None = None,
    project_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    return service.listing(ctx.db, ctx.principal, status=status, project_id=project_id)


@router.get("/rfqs/{rfq_id}/suggestion")
def suggestion(rfq_id: uuid.UUID, ctx: ViewCtx) -> dict[str, Any]:
    """Step 1: the RFQ's ranked quotes with the shortlist pre-selected."""
    return service.suggestion(ctx.db, ctx.principal, rfq_id)


@router.post("", status_code=201)
def propose(body: ProposeIn, ctx: ProposeCtx) -> dict[str, Any]:
    return service.propose(ctx.db, ctx.principal, body.rfq_id, body.vendor_org_ids)


@router.get("/{negotiation_id}")
def negotiation(negotiation_id: uuid.UUID, ctx: ViewCtx) -> dict[str, Any]:
    return service.get(ctx.db, ctx.principal, negotiation_id)


@router.post("/{negotiation_id}/approve-technical")
def approve_technical(negotiation_id: uuid.UUID, ctx: TechnicalCtx) -> dict[str, Any]:
    return service.approve(ctx.db, ctx.principal, negotiation_id, "technical")


@router.post("/{negotiation_id}/approve-commercial")
def approve_commercial(negotiation_id: uuid.UUID, ctx: CommercialCtx) -> dict[str, Any]:
    return service.approve(ctx.db, ctx.principal, negotiation_id, "commercial")


@router.post("/{negotiation_id}/rounds", status_code=201)
def start_round(negotiation_id: uuid.UUID, body: RoundIn, ctx: RunCtx) -> dict[str, Any]:
    return service.start_round(ctx.db, ctx.principal, negotiation_id, **body.model_dump())


@router.post("/{negotiation_id}/rounds/close")
def close_round(negotiation_id: uuid.UUID, ctx: RunCtx) -> dict[str, Any]:
    return service.close_round(ctx.db, ctx.principal, negotiation_id)


@router.post("/{negotiation_id}/finalise")
def finalise(negotiation_id: uuid.UUID, body: FinaliseIn, ctx: RunCtx) -> dict[str, Any]:
    return service.finalise(ctx.db, ctx.principal, negotiation_id, **body.model_dump())


@router.post("/{negotiation_id}/cancel")
def cancel(negotiation_id: uuid.UUID, body: CancelIn, ctx: RunCtx) -> dict[str, Any]:
    return service.cancel(ctx.db, ctx.principal, negotiation_id, body.reason)
