"""Organisation configuration (own organisation) and lifecycle (platform)."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, EmailStr, Field

from app.core.errors import Forbidden, NotAvailable
from app.core.http import ContextDep, RequestContext, requires_platform
from app.platform.organisations import org_chart, service

router = APIRouter()
PlatformCtx = Annotated[RequestContext, Depends(requires_platform("organisations.manage"))]


def own_org(ctx: ContextDep, permission: str | None = None) -> RequestContext:
    if ctx.principal.is_platform or ctx.principal.org_kind.value != "buyer":
        raise NotAvailable()
    if permission and permission not in ctx.principal.permissions:
        raise Forbidden()
    return ctx


def configure(ctx: ContextDep) -> RequestContext:
    return own_org(ctx, "organisations.configure")


ConfigureCtx = Annotated[RequestContext, Depends(configure)]


class ProfilePatch(BaseModel):
    model_config = {"extra": "forbid"}
    address: str | None = Field(default=None, max_length=500)
    city: str | None = Field(default=None, max_length=100)
    state: str | None = Field(default=None, max_length=100)
    employees: int | None = Field(default=None, ge=0)
    purchase_team_size: int | None = Field(default=None, ge=0)
    sites: int | None = Field(default=None, ge=0)
    contact_name: str | None = Field(default=None, max_length=200)
    contact_email: EmailStr | None = None
    contact_phone: str | None = Field(default=None, max_length=20)


class RulesPatch(BaseModel):
    model_config = {"extra": "forbid"}
    company_size: Literal["small", "medium", "large"] | None = None
    business_model: Literal["epc", "civil", "manufacturer", "general_contractor"] | None = None
    min_quotations: int | None = Field(default=None, ge=1, le=20)
    stock_guard: Literal["off", "warn", "block"] | None = None
    match_tolerance_bp: int | None = Field(default=None, ge=0, le=10000)
    non_l1_reason_required: bool | None = None
    gst_hold_enabled: bool | None = None
    capex_justification_required: bool | None = None
    rfq_buffer_days: int | None = Field(default=None, ge=0, le=365)
    plan_due_soon_days: int | None = Field(default=None, ge=1, le=365)


class PresetIn(BaseModel):
    code: Literal["simple", "small_business", "mid_size", "large_enterprise"]


class StatusChange(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class ChartEntry(BaseModel):
    """One person in the chart. `id` is sent back on an edit so the links survive."""

    model_config = {"extra": "forbid"}

    id: uuid.UUID | None = None
    full_name: str = Field(min_length=1, max_length=200)
    designation: str | None = Field(default=None, max_length=100)
    role_code: str | None = Field(default=None, max_length=40)
    reports_to: uuid.UUID | None = None
    user_id: uuid.UUID | None = None


class ChartIn(BaseModel):
    model_config = {"extra": "forbid"}

    entries: list[ChartEntry] = Field(max_length=org_chart.MAX_ROWS)


@router.get("/organisation/chart")
def get_org_chart(ctx: ContextDep) -> list[dict[str, Any]]:
    """Step 3 of the wizard, and the "Chart and flow" view afterwards."""
    own_org(ctx)
    return org_chart.chart(ctx.db)


@router.put("/organisation/chart")
def put_org_chart(body: ChartIn, ctx: ConfigureCtx) -> list[dict[str, Any]]:
    """Save the whole chart at once, as the wizard does. A rejected save changes nothing."""
    entries = [e.model_dump() for e in body.entries]
    return org_chart.save(ctx.db, ctx.principal, entries)


@router.get("/organisation")
def get_organisation(ctx: ContextDep) -> dict[str, Any]:
    own_org(ctx)
    return service.read(ctx.db, ctx.principal.org_id)


@router.patch("/organisation/profile")
def patch_profile(body: ProfilePatch, ctx: ConfigureCtx) -> dict[str, Any]:
    service.update_profile(
        ctx.db,
        org_id=ctx.principal.org_id,
        actor=ctx.principal.user_id,
        changes=body.model_dump(exclude_unset=True),
    )
    return service.read(ctx.db, ctx.principal.org_id)


@router.post("/organisation/rule-preset")
def apply_preset(body: PresetIn, ctx: ConfigureCtx) -> dict[str, Any]:
    service.apply_rule_preset(
        ctx.db, org_id=ctx.principal.org_id, actor=ctx.principal.user_id, code=body.code
    )
    return service.read(ctx.db, ctx.principal.org_id)


@router.patch("/organisation/rules")
def patch_rules(body: RulesPatch, ctx: ConfigureCtx) -> dict[str, Any]:
    service.update_rules(
        ctx.db,
        org_id=ctx.principal.org_id,
        actor=ctx.principal.user_id,
        changes=body.model_dump(exclude_unset=True),
    )
    return service.read(ctx.db, ctx.principal.org_id)


@router.get("/platform/organisations")
def list_organisations(ctx: PlatformCtx, status: str | None = None) -> list[dict[str, Any]]:
    return service.list_by_status(ctx.db, status)


# Activation lives in onboarding: it must appoint the initial Super Admin atomically.


def _change(
    org_id: uuid.UUID, action: str, body: StatusChange, ctx: RequestContext
) -> dict[str, str]:
    new = service.change_status(
        ctx.db,
        org_id=org_id,
        action=action,
        actor=ctx.principal.user_id,
        actor_org=ctx.principal.org_id,
        reason=body.reason,
    )
    return {"status": new.value}


@router.post("/platform/organisations/{org_id}/suspend")
def suspend(org_id: uuid.UUID, body: StatusChange, ctx: PlatformCtx) -> dict[str, str]:
    return _change(org_id, "suspend", body, ctx)


@router.post("/platform/organisations/{org_id}/reinstate")
def reinstate(org_id: uuid.UUID, body: StatusChange, ctx: PlatformCtx) -> dict[str, str]:
    return _change(org_id, "reinstate", body, ctx)
