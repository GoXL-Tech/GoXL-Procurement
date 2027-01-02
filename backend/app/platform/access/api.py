"""Access Control endpoints for a buyer organisation's administrators."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field, model_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings, get_settings
from app.core.errors import Forbidden, NotAvailable
from app.core.http import ContextDep, RequestContext, requires_platform
from app.integrations.messaging import Messaging
from app.platform.access import recovery, service
from app.platform.identity.public import user_status
from app.platform.organisations.public import get_name

tenant = APIRouter(prefix="/access", tags=["access"])
router = APIRouter()


def manage(ctx: ContextDep) -> RequestContext:
    if ctx.principal.org_kind.value != "buyer":
        raise NotAvailable()  # vendors and the platform have no buyer administration
    if "access.manage" not in ctx.principal.permissions:
        raise Forbidden()
    return ctx


ManageCtx = Annotated[RequestContext, Depends(manage)]


class Roles(BaseModel):
    roles: list[str] = Field(max_length=20)


class Overrides(BaseModel):
    grant: list[str] = Field(default_factory=list, max_length=200)
    deny: list[str] = Field(default_factory=list, max_length=200)


class RoleDefaults(BaseModel):
    grant: list[str] = Field(default_factory=list, max_length=200)
    revoke: list[str] = Field(default_factory=list, max_length=200)


class Inheritance(BaseModel):
    inherits: list[str] = Field(max_length=20)


class Scope(BaseModel):
    type: Literal["project", "department", "site", "store"]
    id: uuid.UUID | None = None  # None = all of this type


class Scopes(BaseModel):
    scopes: list[Scope] = Field(max_length=500)


class NewUser(BaseModel):
    """Create a colleague. No password is chosen here and none is ever shown: the person
    sets their own through a single-use link (screen 5, production note)."""

    model_config = {"extra": "forbid"}

    full_name: str = Field(min_length=1, max_length=200)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=20)
    roles: list[str] = Field(default_factory=list, max_length=20)
    scopes: list[Scope] = Field(default_factory=list, max_length=500)

    @model_validator(mode="after")
    def _one_contact(self) -> NewUser:
        if not (self.email or self.phone):
            raise ValueError("an email address or phone number is required to send the link")
        return self


def _send_setup_link(
    request: Request, ctx: RequestContext, invited: service.InvitedUser, *, first_time: bool
) -> None:
    company = get_name(ctx.db, ctx.principal.org_id) or "Your company"
    link = f"{get_settings().public_base_url}/reset-password#token={invited.token}"
    opening = (
        f"{company} has created an account for you on Go Procurement Suite."
        if first_time
        else f"A new set-password link was requested for your {company} account."
    )
    body = f"{opening} Set your password to sign in (the link works for 7 days): {link}"
    if invited.email:
        request.app.state.messaging.email.send_email(
            invited.email, "Set your password for Go Procurement Suite", body
        )
    else:
        assert invited.phone is not None
        request.app.state.messaging.sms.send_sms(invited.phone, body)


@tenant.get("/users")
def list_users(ctx: ManageCtx) -> list[dict[str, Any]]:
    """The accounts list: everyone in this company, with roles and scopes."""
    return service.org_users(ctx.db)


@tenant.post("/users", status_code=201)
def create_user(body: NewUser, request: Request, ctx: ManageCtx) -> dict[str, Any]:
    try:
        with ctx.db.begin_nested():
            invited = service.invite_user(
                ctx.db,
                ctx.principal,
                full_name=body.full_name,
                email=str(body.email) if body.email else None,
                phone=body.phone,
                roles=set(body.roles),
                scopes=[(s.type, s.id) for s in body.scopes],
            )
    except IntegrityError as exc:
        raise HTTPException(409, "an account with this email or phone already exists") from exc
    _send_setup_link(request, ctx, invited, first_time=True)
    created = next(u for u in service.org_users(ctx.db) if u["user_id"] == invited.user_id)
    return created


@tenant.post("/users/{user_id}/password-setup", status_code=204)
def resend_password_setup(user_id: uuid.UUID, request: Request, ctx: ManageCtx) -> None:
    """The reference's "generate a new password", as production does it: a fresh link,
    never a password the administrator can read."""
    invited = service.reissue_password_setup(ctx.db, ctx.principal, user_id=user_id)
    _send_setup_link(request, ctx, invited, first_time=False)


class Designations(BaseModel):
    """role code -> what this company calls it. An empty name restores the system name."""

    model_config = {"extra": "forbid"}

    names: dict[str, str] = Field(max_length=40)


@tenant.get("/designations")
def designations(ctx: ManageCtx) -> dict[str, str]:
    return service.designation_names(ctx.db)


@tenant.put("/designations")
def put_designations(body: Designations, ctx: ManageCtx) -> dict[str, str]:
    return service.rename_designations(ctx.db, ctx.principal, body.names)


@tenant.get("/roles")
def roles(ctx: ManageCtx) -> list[dict[str, Any]]:
    rows = ctx.db.execute(
        text("SELECT code, name, source FROM system_roles WHERE org_kind = 'buyer' ORDER BY name")
    ).all()
    perms = service.role_permissions(ctx.db, ctx.principal.org_id, [r.code for r in rows])
    renamed = service.designation_names(ctx.db)
    return [
        {
            "code": r.code,
            "name": renamed.get(r.code, r.name),
            "system_name": r.name,
            "renamed": r.code in renamed,
            "source": r.source,
            "default_permissions": sorted(perms[r.code]),
        }
        for r in rows
    ]


@tenant.get("/users/{user_id}/permissions")
def user_permissions(user_id: uuid.UUID, ctx: ManageCtx) -> dict[str, Any]:
    if user_status(ctx.db, user_id) is None:
        raise NotAvailable()
    e = service.explain(
        ctx.db, org_id=ctx.principal.org_id, org_kind=ctx.principal.org_kind, user_id=user_id
    )
    return e.__dict__


@tenant.put("/users/{user_id}/roles", status_code=204)
def put_roles(user_id: uuid.UUID, body: Roles, ctx: ManageCtx) -> None:
    service.set_roles(ctx.db, ctx.principal, user_id=user_id, roles=set(body.roles))


@tenant.put("/users/{user_id}/overrides", status_code=204)
def put_overrides(user_id: uuid.UUID, body: Overrides, ctx: ManageCtx) -> None:
    service.set_overrides(
        ctx.db, ctx.principal, user_id=user_id, grant=set(body.grant), deny=set(body.deny)
    )


@tenant.put("/users/{user_id}/scopes", status_code=204)
def put_scopes(user_id: uuid.UUID, body: Scopes, ctx: ManageCtx) -> None:
    service.set_scopes(
        ctx.db, ctx.principal, user_id=user_id, scopes=[(s.type, s.id) for s in body.scopes]
    )


@tenant.put("/roles/{role}/permissions", status_code=204)
def put_role_defaults(role: str, body: RoleDefaults, ctx: ManageCtx) -> None:
    service.set_role_defaults(
        ctx.db, ctx.principal, role=role, grant=set(body.grant), revoke=set(body.revoke)
    )


@tenant.put("/roles/{role}/inherits", status_code=204)
def put_inheritance(role: str, body: Inheritance, ctx: ManageCtx) -> None:
    service.set_inheritance(ctx.db, ctx.principal, role=role, inherits=set(body.inherits))


class StatusIn(BaseModel):
    model_config = {"extra": "forbid"}
    status: Literal["active", "disabled"]
    reason: str | None = Field(default=None, max_length=500)


@tenant.put("/users/{user_id}/status", status_code=204)
def put_status(user_id: uuid.UUID, body: StatusIn, ctx: ManageCtx) -> None:
    service.set_user_status(
        ctx.db, ctx.principal, user_id=user_id, status=body.status, reason=body.reason
    )


# -- Super Admin recovery: organisation side ---------------------------------------------


class CancelIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class AcceptIn(BaseModel):
    code: str = Field(pattern=r"^\s*\d{8}\s*$")


def buyer_member(ctx: ContextDep) -> RequestContext:
    if ctx.principal.org_kind.value != "buyer":
        raise NotAvailable()
    return ctx


MemberCtx = Annotated[RequestContext, Depends(buyer_member)]


@tenant.get("/recovery-cases")
def org_recovery_cases(ctx: ManageCtx) -> list[dict[str, Any]]:
    return recovery.list_cases(ctx.db, ctx.principal.org_id)


@tenant.get("/recovery-cases/mine")
def own_recovery_case(ctx: MemberCtx) -> dict[str, Any] | None:
    """The caller's own approved case, or null. Needs no permission: the nominee has none."""
    return recovery.own_case(ctx.db, ctx.principal)


@tenant.post("/recovery-cases/{case_id}/cancel", status_code=204)
def org_cancel(case_id: uuid.UUID, body: CancelIn, ctx: ManageCtx) -> None:
    recovery.cancel_case(ctx.db, ctx.principal, case_id=case_id, reason=body.reason)


@tenant.post("/recovery-cases/{case_id}/request-code", status_code=202)
def request_code(
    case_id: uuid.UUID,
    request: Request,
    ctx: MemberCtx,
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, object]:
    messaging: Messaging = request.app.state.messaging
    result = recovery.request_code(settings, messaging, ctx.principal, case_id=case_id)
    errors = {"not_found": 404, "closed": 409, "not_ready": 409, "locked": 429, "rate_limited": 429}
    if result != "ok":
        raise HTTPException(errors[result], f"recovery {result.replace('_', ' ')}")
    return {"status": "code sent", "valid_minutes": settings.recovery_code_ttl_minutes}


@tenant.post("/recovery-cases/{case_id}/accept")
def accept(
    case_id: uuid.UUID,
    body: AcceptIn,
    ctx: MemberCtx,
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, str]:
    result = recovery.accept_case(settings, ctx.principal, case_id=case_id, code=body.code)
    errors = {
        "not_found": 404,
        "closed": 409,
        "not_ready": 409,
        "expired": 410,
        "locked": 429,
        "invalid": 400,
        "no_code": 409,
    }
    if result != "ok":
        raise HTTPException(errors[result], f"recovery {result.replace('_', ' ')}")
    return {"status": "completed"}


router.include_router(tenant)


@router.get("/me/access", tags=["access"])
def my_access(ctx: ContextDep) -> dict[str, Any]:
    """Who is signed in and what they may do, so a page can offer only what will work. Of
    the caller and nobody else; every route still checks for itself."""
    return service.own_access(ctx.db, ctx.principal)


# -- Super Admin recovery: platform side (explicit recovery authority only) --------------

RecoveryCtx = Annotated[RequestContext, Depends(requires_platform("access.recover_super_admin"))]


@dataclass(frozen=True)
class DocumentRule:
    pattern: re.Pattern[str]
    message: str


# Each document type is validated on its own (founder correction 22 Nov 2026). Only the
# Aadhaar rule concerns 12-digit numbers: the full Aadhaar number is never accepted.
DOCUMENT_RULES: dict[str, DocumentRule] = {
    # Passport numbers (Indian: one letter + seven digits; other countries vary).
    "passport": DocumentRule(
        re.compile(r"[A-Z0-9]{6,15}"), "passport number must be 6-15 letters or digits"
    ),
    # Indian driving licence numbers, with or without spaces, hyphens or slashes.
    "driving_licence": DocumentRule(
        re.compile(r"[A-Z0-9](?:[A-Z0-9 /-]{4,22})[A-Z0-9]"),
        "driving licence number must be 6-24 letters, digits, spaces, '-' or '/'",
    ),
    # Voter ID (EPIC): current format three letters + seven digits; legacy state formats
    # include digits and '/'.
    "voter_id": DocumentRule(
        re.compile(r"[A-Z0-9](?:[A-Z0-9 /-]{4,18})[A-Z0-9]"),
        "voter ID number must be 6-20 letters, digits, spaces, '-' or '/'",
    ),
    # Masked Aadhaar only: last four digits, optionally with an XXXX-XXXX- prefix.
    "masked_aadhaar": DocumentRule(
        re.compile(r"(?:[X*]{4}[ -]?){2}\d{4}|\d{4}"),
        "Aadhaar must be masked: only the last four digits (e.g. XXXX-XXXX-1234)",
    ),
}


class AuthorityEvidence(BaseModel):
    """Independent evidence that the requester may act for the organisation."""

    model_config = {"extra": "forbid"}
    type: str = Field(min_length=3, max_length=100)  # e.g. board resolution, authority letter
    reference: str = Field(min_length=1, max_length=100)


class Verification(BaseModel):
    """Recovery identity verification (founder decision 22 Nov 2026, ADR-0014).

    Records method, document type, reference, verifier and timestamp only. There is no
    field for document images or copies: full identity documents are not retained.
    Aadhaar is accepted only masked (last four digits).
    """

    model_config = {"extra": "forbid"}
    method: Literal["in_person", "video_call"]
    document_type: Literal["passport", "driving_licence", "voter_id", "masked_aadhaar"]
    document_reference: str = Field(min_length=4, max_length=40)
    verified_by: str = Field(min_length=3, max_length=200)
    verified_at: datetime
    authority_evidence: list[AuthorityEvidence] = Field(default_factory=list, max_length=10)
    notes: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _rules(self) -> Verification:
        ref = re.sub(r"\s+", " ", self.document_reference.strip().upper())
        rule = DOCUMENT_RULES[self.document_type]
        if not rule.pattern.fullmatch(ref):
            raise ValueError(rule.message)
        if self.document_type == "masked_aadhaar":
            ref = "XXXX-XXXX-" + ref[-4:]
        self.document_reference = ref
        now = datetime.now(UTC)
        verified = (
            self.verified_at if self.verified_at.tzinfo else self.verified_at.replace(tzinfo=UTC)
        )
        if verified > now + timedelta(minutes=5):
            raise ValueError("verified_at cannot be in the future")
        return self


class OpenCase(BaseModel):
    model_config = {"extra": "forbid"}
    nominee_user_id: uuid.UUID
    verification: Verification


@router.post("/platform/organisations/{org_id}/recovery-cases", status_code=201)
def open_case(org_id: uuid.UUID, body: OpenCase, ctx: RecoveryCtx) -> dict[str, Any]:
    return recovery.open_case(
        ctx.db,
        ctx.principal,
        org_id=org_id,
        nominee_user_id=body.nominee_user_id,
        verification=body.verification.model_dump(mode="json"),
    )


@router.get("/platform/organisations/{org_id}/recovery-cases")
def platform_cases(org_id: uuid.UUID, ctx: RecoveryCtx) -> list[dict[str, Any]]:
    return recovery.list_cases(ctx.db, org_id)


@router.post("/platform/recovery-cases/{case_id}/approve")
def approve(
    case_id: uuid.UUID,
    request: Request,
    ctx: RecoveryCtx,
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    messaging: Messaging = request.app.state.messaging
    return recovery.approve_case(ctx.db, ctx.principal, settings, messaging, case_id=case_id)


@router.post("/platform/recovery-cases/{case_id}/cancel", status_code=204)
def platform_cancel(case_id: uuid.UUID, body: CancelIn, ctx: RecoveryCtx) -> None:
    recovery.cancel_case(ctx.db, ctx.principal, case_id=case_id, reason=body.reason)
