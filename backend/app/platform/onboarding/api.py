"""Public registration endpoints."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, EmailStr, Field

from app.core.errors import Forbidden
from app.core.http import RequestContext, requires_platform
from app.platform.identity.public import InvalidInput, org_users_brief
from app.platform.onboarding import service
from app.platform.organisations.public import (
    CompanyProfile,
    InvalidIdentifier,
    suggest_company_size,
)

router = APIRouter(tags=["registration"])
router_platform = router
PlatformCtx = Annotated[RequestContext, Depends(requires_platform("organisations.manage"))]


class CompanyIn(BaseModel):
    """Registration wizard step 2 (screen 2). Name and business type are required."""

    model_config = {"extra": "forbid"}
    legal_name: str = Field(min_length=2, max_length=200)
    business_model: Literal["epc", "civil", "manufacturer", "general_contractor"]
    gstin: str | None = Field(default=None, max_length=15)
    pan: str | None = Field(default=None, max_length=10)
    cin: str | None = Field(default=None, max_length=21)
    address: str | None = Field(default=None, max_length=500)
    city: str | None = Field(default=None, max_length=100)
    state: str | None = Field(default=None, max_length=100)
    employees: int | None = Field(default=None, ge=0)
    purchase_team_size: int | None = Field(default=None, ge=0)
    sites: int | None = Field(default=None, ge=0)
    contact_name: str | None = Field(default=None, max_length=200)
    contact_email: EmailStr | None = None
    contact_phone: str | None = Field(default=None, max_length=20)
    company_size: Literal["small", "medium", "large"] | None = None


class BuyerRegistration(BaseModel):
    model_config = {"extra": "forbid"}
    signup_ticket: str = Field(min_length=20, max_length=200)
    full_name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=256)
    company: CompanyIn


class Registered(BaseModel):
    org_id: uuid.UUID
    user_id: uuid.UUID
    status: Literal["pending_activation"] = "pending_activation"
    message: str = "Registration received. GoXL will activate your workspace."


class SizeSuggestion(BaseModel):
    employees: int
    suggested: Literal["small", "medium", "large"]
    note: str = (
        "Suggestion only, from the reference bands (up to ~50, ~50-500, 500+). "
        "Company size does not choose the organisation's rule preset."
    )


@router.get("/register/size-suggestion", response_model=SizeSuggestion)
def size_suggestion(employees: int = Query(ge=0, le=10_000_000)) -> SizeSuggestion:
    return SizeSuggestion(employees=employees, suggested=suggest_company_size(employees))


@router.post("/register/buyer", response_model=Registered, status_code=201)
def register_buyer(body: BuyerRegistration) -> Registered:
    try:
        result = service.register_buyer(
            ticket=body.signup_ticket,
            full_name=body.full_name,
            password=body.password,
            company=CompanyProfile(**body.company.model_dump()),
        )
    except service.TicketInvalid as exc:
        raise HTTPException(400, "Verification expired or already used; verify again") from exc
    except (InvalidIdentifier, InvalidInput) as exc:
        raise HTTPException(422, str(exc)) from exc
    except service.Duplicate as exc:
        raise HTTPException(409, str(exc)) from exc
    return Registered(org_id=result.org_id, user_id=result.user_id)


# -- GoXL activation with the initial Super Admin (Platform Administrator) ---------------


class Activation(BaseModel):
    model_config = {"extra": "forbid"}
    initial_super_admin_user_id: uuid.UUID
    reason: str | None = Field(default=None, max_length=500)


def _platform_bootstrap(ctx: PlatformCtx) -> RequestContext:
    if "access.assign_initial_admin" not in ctx.principal.permissions:
        raise Forbidden()
    return ctx


BootstrapCtx = Annotated[RequestContext, Depends(_platform_bootstrap)]


@router_platform.get("/platform/organisations/{org_id}/users")
def organisation_users(org_id: uuid.UUID, ctx: BootstrapCtx) -> list[dict[str, object]]:
    """Candidates for initial Super Admin: name, contact, verification and status only."""
    return org_users_brief(ctx.db, org_id)


@router_platform.post("/platform/organisations/{org_id}/activate")
def activate(org_id: uuid.UUID, body: Activation, ctx: BootstrapCtx) -> dict[str, str]:
    status = service.activate_with_initial_super_admin(
        ctx.db,
        org_id=org_id,
        user_id=body.initial_super_admin_user_id,
        actor=ctx.principal,
        reason=body.reason,
    )
    return {"status": status}
