"""Public registration endpoints."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, EmailStr, Field

from app.platform.identity.public import InvalidInput
from app.platform.onboarding import service
from app.platform.organisations.public import (
    CompanyProfile,
    InvalidIdentifier,
    suggest_company_size,
)

router = APIRouter(prefix="/register", tags=["registration"])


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


@router.get("/size-suggestion", response_model=SizeSuggestion)
def size_suggestion(employees: int = Query(ge=0, le=10_000_000)) -> SizeSuggestion:
    return SizeSuggestion(employees=employees, suggested=suggest_company_size(employees))


@router.post("/buyer", response_model=Registered, status_code=201)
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
