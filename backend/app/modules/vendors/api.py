"""Vendor endpoints: self-registration, the vendor's own profile and buyer relationships,
the company's Vendor Management screen (screen 06) and its two-step approval (ADR-0016)."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.errors import Conflict, Forbidden, NotAvailable
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.modules.vendors import (
    bank,
    compliance,
    dashboard,
    expiry,
    opening,
    service,
    tax_check,
    team,
)
from app.modules.vendors.public import CAPABILITY
from app.platform.documents.public import InvalidDocument
from app.platform.entitlements.public import requires
from app.platform.identity.public import InvalidInput
from app.platform.organisations.public import InvalidIdentifier, get_name

router = APIRouter(tags=["vendors"])

BuyerView = Annotated[RequestContext, Depends(requires(CAPABILITY, "vendors.view"))]
BuyerManage = Annotated[RequestContext, Depends(requires(CAPABILITY, "vendors.manage"))]
BuyerApprove = Annotated[
    RequestContext, Depends(requires(CAPABILITY, "vendors.relationship.approve"))
]
BuyerBank = Annotated[RequestContext, Depends(requires(CAPABILITY, "vendors.bank.view"))]
BuyerCheck = Annotated[RequestContext, Depends(requires(CAPABILITY, "vendors.relationship.check"))]


def _vendor(ctx: ContextDep) -> RequestContext:
    """Vendor-side routes: vendor organisations only (others get 404), then permission.
    The first use also marks an account added by a company as claimed."""
    if ctx.principal.org_kind is not OrgKind.VENDOR:
        raise NotAvailable()
    if "vendors.profile.manage" not in ctx.principal.permissions:
        raise Forbidden()
    service.mark_claimed(ctx.db, ctx.principal)
    return ctx


VendorCtx = Annotated[RequestContext, Depends(_vendor)]


def _vendor_admin(ctx: VendorCtx) -> RequestContext:
    if "vendors.team.manage" not in ctx.principal.permissions:
        raise Forbidden()
    return ctx


VendorAdminCtx = Annotated[RequestContext, Depends(_vendor_admin)]

VendorKind = Literal["material_supplier", "service_provider", "contractor", "both"]
DeliveryMode = Literal["own_fleet", "logistics_partners", "ex_works", "own_fleet_and_rail"]
States = Annotated[list[Annotated[str, Field(max_length=60)]], Field(max_length=36)]
Experience = Annotated[str | None, Field(default=None, max_length=2000)]
VendorType = Literal["manufacturer", "trader", "stockist", "fabricator", "distributor"]
Category = Annotated[str, Field(min_length=1, max_length=60)]
Categories = Annotated[list[Category], Field(max_length=30)]
Certificates = Annotated[list[Annotated[str, Field(max_length=200)]], Field(max_length=30)]
Percent = Annotated[int, Field(ge=0, le=100)]
Reason = Annotated[str | None, Field(default=None, max_length=500)]


def _invalid(exc: Exception) -> HTTPException:
    return HTTPException(422, str(exc))


# -- registration -------------------------------------------------------------------------


class VendorIn(BaseModel):
    """Register vendor form (screen 06a). Name, GSTIN and one category are required."""

    model_config = {"extra": "forbid"}
    legal_name: str = Field(min_length=2, max_length=200)
    gstin: str = Field(min_length=15, max_length=15)
    pan: str | None = Field(default=None, max_length=10)
    vendor_kind: VendorKind
    vendor_type: VendorType | None = None
    product_categories: Categories = []
    service_categories: Categories = []
    contact_name: str | None = Field(default=None, max_length=200)
    contact_email: EmailStr | None = None
    contact_phone: str | None = Field(default=None, max_length=20)
    address: str | None = Field(default=None, max_length=500)
    city: str | None = Field(default=None, max_length=100)
    state: str | None = Field(default=None, max_length=100)
    payment_terms: str | None = Field(default=None, max_length=200)
    certificates: Certificates = []
    operating_states: States = []
    past_experience: Experience = None
    delivery_mode: DeliveryMode | None = None


class VendorRegistration(BaseModel):
    model_config = {"extra": "forbid"}
    signup_ticket: str = Field(min_length=20, max_length=200)
    full_name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=256)
    vendor: VendorIn


class Registered(BaseModel):
    org_id: uuid.UUID
    user_id: uuid.UUID
    message: str = (
        "Registration received. Upload your GST certificate and PAN card; each company you "
        "work with checks them and approves you before sending you RFQs."
    )


@router.post("/vendors/register", response_model=Registered, status_code=201)
def register(body: VendorRegistration) -> Registered:
    try:
        result = service.register_vendor(
            ticket=body.signup_ticket,
            full_name=body.full_name,
            password=body.password,
            details=service.VendorDetails(**body.vendor.model_dump()),
        )
    except service.TicketInvalid as exc:
        raise HTTPException(400, "Verification expired or already used; verify again") from exc
    except (InvalidIdentifier, InvalidInput, service.InvalidVendorData) as exc:
        raise _invalid(exc) from exc
    except service.Duplicate as exc:
        raise HTTPException(409, str(exc)) from exc
    return Registered(org_id=result.org_id, user_id=result.user_id)


# -- vendor: own profile and relationships --------------------------------------------------


class ProfilePatch(BaseModel):
    model_config = {"extra": "forbid"}
    contact_name: str | None = Field(default=None, max_length=200)
    contact_email: EmailStr | None = None
    contact_phone: str | None = Field(default=None, max_length=20)
    address: str | None = Field(default=None, max_length=500)
    city: str | None = Field(default=None, max_length=100)
    state: str | None = Field(default=None, max_length=100)
    vendor_kind: VendorKind | None = None
    vendor_type: VendorType | None = None
    product_categories: Categories | None = None
    service_categories: Categories | None = None
    payment_terms: str | None = Field(default=None, max_length=200)
    certificates: Certificates | None = None
    operating_states: States | None = None
    past_experience: Experience = None
    delivery_mode: DeliveryMode | None = None


class Note(BaseModel):
    model_config = {"extra": "forbid"}
    note: Reason = None


@router.get("/vendors/me/dashboard")
def my_dashboard(ctx: VendorCtx) -> dict[str, Any]:
    """Vendor Portal home (screen 14): status, counts and the action-required list."""
    return dashboard.dashboard(ctx.db, ctx.principal)


@router.get("/vendors/me/profile")
def my_profile(ctx: VendorCtx) -> dict[str, Any]:
    return service.own_profile(ctx.db, ctx.principal)


@router.patch("/vendors/me/profile")
def patch_my_profile(body: ProfilePatch, ctx: VendorCtx) -> dict[str, Any]:
    changes = body.model_dump(exclude_unset=True)
    if changes.get("vendor_kind", "") is None:
        raise HTTPException(422, "vendor kind cannot be empty")
    try:
        return service.update_own_profile(ctx.db, ctx.principal, changes)
    except service.InvalidVendorData as exc:
        raise _invalid(exc) from exc


@router.get("/vendors/me/tax-checks")
def my_tax_checks(ctx: VendorCtx) -> list[dict[str, Any]]:
    """Every GSTIN / PAN check run on this vendor, newest first."""
    return tax_check.history(ctx.db, ctx.principal.org_id)


@router.post("/vendors/me/tax-check", status_code=201)
def run_my_tax_check(ctx: VendorCtx) -> dict[str, Any]:
    return tax_check.run_check(
        ctx.db,
        vendor_org_id=ctx.principal.org_id,
        requested_by_org=ctx.principal.org_id,
        requested_by_user=ctx.principal.user_id,
    )


class Member(BaseModel):
    model_config = {"extra": "forbid"}
    full_name: str = Field(min_length=1, max_length=200)
    email: EmailStr
    admin: bool = False


class MemberStatus(BaseModel):
    model_config = {"extra": "forbid"}
    status: Literal["active", "disabled"]
    reason: Reason = None


class Application(BaseModel):
    model_config = {"extra": "forbid"}
    company_gstin: str = Field(min_length=15, max_length=15)
    note: Reason = None


@router.get("/vendors/me/team")
def my_team(ctx: VendorAdminCtx) -> list[dict[str, Any]]:
    return team.team(ctx.db)


@router.post("/vendors/me/team", status_code=201)
def add_team_member(body: Member, request: Request, ctx: VendorAdminCtx) -> dict[str, Any]:
    try:
        with ctx.db.begin_nested():
            added = team.add_member(
                ctx.db,
                ctx.principal,
                full_name=body.full_name,
                email=str(body.email),
                admin=body.admin,
            )
    except IntegrityError as exc:
        raise HTTPException(409, "an account with this email already exists") from exc
    vendor = get_name(ctx.db, ctx.principal.org_id) or "Your company"
    link = f"{get_settings().public_base_url}/reset-password#token={added.token}"
    request.app.state.messaging.email.send_email(
        added.email,
        "You have been added to your company's vendor account",
        f"{vendor} has added you to its vendor account on Go Procurement Suite. "
        f"Set your password to sign in (the link works for 7 days): {link}",
    )
    return next(m for m in team.team(ctx.db) if m["user_id"] == added.user_id)


@router.put("/vendors/me/team/{user_id}/status", status_code=204)
def set_team_member_status(user_id: uuid.UUID, body: MemberStatus, ctx: VendorAdminCtx) -> None:
    team.set_status(ctx.db, ctx.principal, user_id=user_id, status=body.status, reason=body.reason)


@router.post("/vendors/me/applications", status_code=201)
def apply(body: Application, ctx: VendorCtx) -> dict[str, Any]:
    """Ask to work with a company, found by its GSTIN."""
    return service.apply_to_company(ctx.db, ctx.principal, gstin=body.company_gstin, note=body.note)


@router.get("/vendors/me/relationships")
def my_relationships(ctx: VendorCtx) -> list[dict[str, Any]]:
    return service.own_relationships(ctx.db, ctx.principal)


@router.post("/vendors/me/relationships/{relationship_id}/{action}")
def answer(
    relationship_id: uuid.UUID,
    action: Literal["accept", "decline", "respond", "withdraw"],
    body: Note,
    ctx: VendorCtx,
) -> dict[str, str]:
    status = service.respond(
        ctx.db, ctx.principal, relationship_id=relationship_id, action=action, note=body.note
    )
    return {"status": status}


# -- buyer: Vendor Management (screen 06) -------------------------------------------------


class Card(BaseModel):
    vendor_org_id: uuid.UUID
    display_name: str
    gstin: str
    city: str | None
    state: str | None
    vendor_kind: str
    vendor_type: str | None
    product_categories: list[str]
    service_categories: list[str]
    claimed: bool


class Invite(BaseModel):
    model_config = {"extra": "forbid"}
    vendor_org_id: uuid.UUID | None = None
    gstin: str | None = Field(default=None, min_length=15, max_length=15)
    categories: Categories = []
    vendor_code: str | None = Field(default=None, min_length=1, max_length=40)
    payment_terms: str | None = Field(default=None, max_length=200)


class RelationshipPatch(BaseModel):
    model_config = {"extra": "forbid"}
    vendor_code: str | None = Field(default=None, min_length=1, max_length=40)
    categories: Categories | None = None
    payment_terms: str | None = Field(default=None, max_length=200)
    vendor_since: int | None = Field(default=None, ge=1950, le=2100)


class Decision(BaseModel):
    model_config = {"extra": "forbid"}
    reason: Reason = None


RelStatus = Literal[
    "invited",
    "applied",
    "pending_check",
    "pending_approval",
    "approved",
    "info_requested",
    "rejected",
    "suspended",
    "inactive",
    "blacklisted",
]


@router.get("/vendors/directory", response_model=list[Card])
def search_directory(
    ctx: BuyerView,
    q: Annotated[str | None, Query(max_length=100)] = None,
    gstin: Annotated[str | None, Query(min_length=15, max_length=15)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> list[dict[str, Any]]:
    return service.directory(ctx.db, search=q, gstin=gstin, limit=limit)


@router.get("/vendors/form-options")
def form_options() -> dict[str, Any]:
    """The fixed choices of the vendor form, for the sign-up page (no sign-in needed) and
    the company's "Register vendor" form. Contains no customer data."""
    return {
        "vendor_kinds": list(service.VENDOR_KINDS),
        "vendor_types": list(service.VENDOR_TYPES),
        "delivery_modes": [{"code": c, "name": n} for c, n in service.DELIVERY_MODES.items()],
        "operating_states": list(service.OPERATING_STATES),
        "product_categories": [
            {"code": c, "name": n} for c, n in service.PRODUCT_CATEGORIES.items()
        ],
        "service_categories": [
            {"code": c, "name": n} for c, n in service.SERVICE_CATEGORIES.items()
        ],
    }


@router.get("/vendors/categories")
def categories(ctx: BuyerView) -> list[dict[str, str]]:
    """The fixed product and service categories (JM p.14)."""
    return [
        *(
            {"group": "product", "code": c, "name": n}
            for c, n in service.PRODUCT_CATEGORIES.items()
        ),
        *(
            {"group": "service", "code": c, "name": n}
            for c, n in service.SERVICE_CATEGORIES.items()
        ),
    ]


@router.get("/vendors/relationships")
def relationships(
    ctx: BuyerView,
    status: RelStatus | None = None,
    kind: VendorKind | None = None,
    category: Annotated[str | None, Query(max_length=60)] = None,
    state: Annotated[str | None, Query(max_length=100)] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    serves_state: Annotated[str | None, Query(max_length=100)] = None,
) -> list[dict[str, Any]]:
    """Vendor Management table (JM p.13). `state` is where the vendor is based;
    `serves_state` also matches vendors that list the state as an operating area.
    performance_score, on_time_pct and orders stay null until purchase orders and
    deliveries exist."""
    return service.list_relationships(
        ctx.db,
        status=status,
        kind=kind,
        category=category,
        state=state,
        search=q,
        serves_state=serves_state,
    )


@router.get("/vendors/relationships/summary")
def relationship_summary(ctx: BuyerView) -> dict[str, int]:
    return service.summary(ctx.db)


@router.get("/vendors/relationships/{relationship_id}")
def relationship(relationship_id: uuid.UUID, ctx: BuyerView) -> dict[str, Any]:
    return service.get_relationship(ctx.db, relationship_id)


@router.post("/vendors/relationships", status_code=201)
def invite(body: Invite, ctx: BuyerManage) -> dict[str, Any]:
    try:
        rel_id = service.invite(
            ctx.db,
            ctx.principal,
            vendor_org_id=body.vendor_org_id,
            gstin=body.gstin,
            categories=body.categories,
            vendor_code=body.vendor_code,
            payment_terms=body.payment_terms,
        )
    except service.InvalidVendorData as exc:
        raise _invalid(exc) from exc
    return service.get_relationship(ctx.db, rel_id)


class AddVendor(BaseModel):
    """The company's "Register vendor" form (JM p.13): the vendor form plus this company's
    own vendor code and categories. The contact email receives the claim link."""

    model_config = {"extra": "forbid"}
    vendor: VendorIn
    categories: Categories = []
    vendor_code: str | None = Field(default=None, min_length=1, max_length=40)


def _send_claim(request: Request, email: str, token: str, company: str) -> None:
    link = f"{get_settings().public_base_url}/reset-password#token={token}"
    request.app.state.messaging.email.send_email(
        email,
        "Claim your vendor account",
        f"{company} has added your company as a vendor on Go Procurement Suite. "
        f"Set your password to claim your account (the link works for 7 days): {link}",
    )


@router.post("/vendors/relationships/add-vendor", status_code=201)
def add_vendor(body: AddVendor, request: Request, ctx: BuyerManage) -> dict[str, Any]:
    try:
        added = service.add_vendor_for_company(
            ctx.db,
            ctx.principal,
            service.VendorDetails(**body.vendor.model_dump()),
            categories=body.categories,
            vendor_code=body.vendor_code,
        )
    except (InvalidIdentifier, InvalidInput, service.InvalidVendorData) as exc:
        raise _invalid(exc) from exc
    except service.Duplicate as exc:
        raise HTTPException(409, str(exc)) from exc
    if added.claim_token and added.claim_email:
        _send_claim(request, added.claim_email, added.claim_token, _company_name(ctx))
    out = service.get_relationship(ctx.db, added.relationship_id)
    out["already_registered"] = added.already_registered
    out["claim_link_sent"] = added.claim_token is not None
    return out


@router.post("/vendors/relationships/{relationship_id}/resend-claim", status_code=202)
def resend_claim(relationship_id: uuid.UUID, request: Request, ctx: BuyerManage) -> dict[str, str]:
    email, token = service.resend_claim(ctx.db, ctx.principal, relationship_id)
    _send_claim(request, email, token, _company_name(ctx))
    return {"status": "Claim link sent to the vendor's contact email."}


def _company_name(ctx: RequestContext) -> str:
    return get_name(ctx.db, ctx.principal.org_id) or "A company"


@router.patch("/vendors/relationships/{relationship_id}")
def patch_relationship(
    relationship_id: uuid.UUID, body: RelationshipPatch, ctx: BuyerManage
) -> dict[str, Any]:
    try:
        return service.update_relationship(
            ctx.db, ctx.principal, relationship_id, body.model_dump(exclude_unset=True)
        )
    except service.InvalidVendorData as exc:
        raise _invalid(exc) from exc


class OpeningRecordIn(BaseModel):
    model_config = {"extra": "forbid"}
    orders: Annotated[int, Field(ge=1, le=10**6)]
    price_pct: Percent
    delivery_pct: Percent
    quality_pct: Percent
    terms_pct: Percent
    on_time_pct: Percent


@router.put("/vendors/relationships/{relationship_id}/opening-record")
def set_opening_record(
    relationship_id: uuid.UUID, body: OpeningRecordIn, ctx: BuyerManage
) -> dict[str, int]:
    """How this vendor had performed before the company used this system."""
    return opening.set_opening_record(ctx.db, ctx.principal, relationship_id, body.model_dump())


@router.post("/vendors/relationships/{relationship_id}/tax-check", status_code=201)
def run_tax_check(relationship_id: uuid.UUID, ctx: BuyerCheck) -> dict[str, Any]:
    """Step 1: run a fresh GSTIN / PAN check for a vendor this company is checking."""
    rel = service.get_relationship(ctx.db, relationship_id)
    if rel["status"] not in service.ENGAGED:
        raise Conflict("the vendor has not accepted your invitation yet")
    return tax_check.run_check(
        ctx.db,
        vendor_org_id=rel["vendor_org_id"],
        requested_by_org=ctx.principal.org_id,
        requested_by_user=ctx.principal.user_id,
    )


@router.post("/vendors/relationships/{relationship_id}/application/{action}")
def answer_application(
    relationship_id: uuid.UUID,
    action: Literal["accept_application", "decline_application"],
    body: Decision,
    ctx: BuyerManage,
) -> dict[str, str]:
    """A vendor applied by itself: accept it into the two-step check, or decline."""
    status = service.decide(
        ctx.db,
        ctx.principal,
        relationship_id=relationship_id,
        action=action,
        reason=body.reason,
        step="application",
    )
    return {"status": status}


@router.post("/vendors/relationships/{relationship_id}/check/{action}")
def check_step(
    relationship_id: uuid.UUID,
    action: Literal["mark_checked", "request_info", "reject"],
    body: Decision,
    ctx: BuyerCheck,
) -> dict[str, str]:
    """Step 1: the company's checker passes the vendor for final approval, asks the vendor
    for more information, or rejects it."""
    status = service.decide(
        ctx.db,
        ctx.principal,
        relationship_id=relationship_id,
        action=action,
        reason=body.reason,
        step="check",
    )
    return {"status": status}


@router.post("/vendors/relationships/{relationship_id}/{action}")
def decide(
    relationship_id: uuid.UUID,
    action: Literal[
        "approve",
        "reject",
        "request_info",
        "suspend",
        "reinstate",
        "deactivate",
        "blacklist",
        "remove_blacklist",
    ],
    body: Decision,
    ctx: BuyerApprove,
) -> dict[str, str]:
    """Step 2 and later changes: final approval (never by the person who checked the
    vendor, V12), rejection, suspension, reinstatement, blacklist; `remove_blacklist`
    only by the Super Admin, with a justification (V13)."""
    status = service.decide(
        ctx.db,
        ctx.principal,
        relationship_id=relationship_id,
        action=action,
        reason=body.reason,
        step="approve",
    )
    return {"status": status}


# -- bank accounts ------------------------------------------------------------------------
# Full account numbers never appear in lists; they are returned only by the explicit
# "reveal" calls below, which need a reason, are audited and are never cached.


class BankAccountIn(BaseModel):
    model_config = {"extra": "forbid"}
    account_holder: str = Field(min_length=2, max_length=200)
    bank_name: str = Field(min_length=2, max_length=120)
    branch: str | None = Field(default=None, max_length=120)
    ifsc: str = Field(min_length=11, max_length=11)
    account_type: Literal["savings", "current", "cash_credit", "overdraft"]
    account_number: str = Field(min_length=9, max_length=24)
    make_primary: bool = False


class RevealIn(BaseModel):
    model_config = {"extra": "forbid"}
    reason: str = Field(min_length=3, max_length=300)


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


@router.get("/vendors/me/bank-accounts")
def my_bank_accounts(ctx: VendorCtx) -> list[dict[str, Any]]:
    return bank.own_accounts(ctx.db, ctx.principal)


@router.post("/vendors/me/bank-accounts", status_code=201)
def add_bank_account(body: BankAccountIn, ctx: VendorCtx) -> dict[str, Any]:
    try:
        return bank.add_account(ctx.db, ctx.principal, bank.NewBankAccount(**body.model_dump()))
    except bank.InvalidBankDetails as exc:
        raise _invalid(exc) from exc


@router.post("/vendors/me/bank-accounts/{account_id}/make-primary", status_code=204)
def make_primary(account_id: uuid.UUID, ctx: VendorCtx) -> None:
    bank.make_primary(ctx.db, ctx.principal, account_id)


@router.post("/vendors/me/bank-accounts/{account_id}/deactivate", status_code=204)
def deactivate_bank_account(account_id: uuid.UUID, ctx: VendorCtx) -> None:
    bank.deactivate(ctx.db, ctx.principal, account_id)


@router.get("/vendors/relationships/{relationship_id}/bank-accounts/check")
def bank_accounts_to_check(relationship_id: uuid.UUID, ctx: BuyerCheck) -> list[dict[str, Any]]:
    return bank.accounts_to_check(ctx.db, relationship_id)


@router.get("/vendors/relationships/{relationship_id}/bank-accounts")
def buyer_bank_accounts(relationship_id: uuid.UUID, ctx: BuyerBank) -> list[dict[str, Any]]:
    return bank.buyer_accounts(ctx.db, relationship_id)


@router.post("/vendors/relationships/{relationship_id}/bank-accounts/{account_id}/reveal")
def buyer_reveal(
    relationship_id: uuid.UUID,
    account_id: uuid.UUID,
    body: RevealIn,
    response: Response,
    ctx: BuyerBank,
) -> dict[str, Any]:
    _no_store(response)
    return bank.buyer_reveal(ctx.db, ctx.principal, relationship_id, account_id, body.reason)


@router.post("/vendors/relationships/{relationship_id}/bank-accounts/{account_id}/{action}")
def check_bank_account(
    relationship_id: uuid.UUID,
    account_id: uuid.UUID,
    action: Literal["verify", "reject"],
    body: Decision,
    ctx: BuyerCheck,
) -> dict[str, str]:
    status = bank.check_account(
        ctx.db, ctx.principal, relationship_id, account_id, action=action, reason=body.reason
    )
    return {"status": status}


# -- compliance documents -------------------------------------------------------------------
# Files are never returned inline: each view is a short-lived link for the caller only.

MAX_UPLOAD = 10 * 1024 * 1024
DocType = Literal["gst_certificate", "pan_card", "cancelled_cheque", "certificate", "other"]


@router.get("/vendors/me/documents")
def my_documents(ctx: VendorCtx, include_old: bool = False) -> list[dict[str, Any]]:
    return compliance.own_documents(ctx.db, ctx.principal, include_old=include_old)


@router.post("/vendors/me/documents", status_code=201)
def upload_document(
    ctx: VendorCtx,
    doc_type: Annotated[DocType, Form()],
    file: Annotated[UploadFile, File()],
    title: Annotated[str | None, Form(max_length=200)] = None,
    valid_until: Annotated[date | None, Form()] = None,
    bank_account_id: Annotated[uuid.UUID | None, Form()] = None,
) -> dict[str, Any]:
    data = file.file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "the file is larger than 10 MB")
    try:
        return compliance.upload(
            ctx.db,
            ctx.principal,
            compliance.Upload(
                doc_type=doc_type,
                filename=file.filename or "file",
                data=data,
                title=title,
                valid_until=valid_until,
                bank_account_id=bank_account_id,
            ),
        )
    except (InvalidDocument, compliance.InvalidDocumentRequest) as exc:
        raise _invalid(exc) from exc


@router.post("/vendors/me/documents/{document_id}/link")
def my_document_link(document_id: uuid.UUID, ctx: VendorCtx) -> dict[str, str]:
    return compliance.own_link(ctx.db, ctx.principal, document_id)


@router.post("/vendors/me/documents/{document_id}/withdraw", status_code=204)
def withdraw_document(document_id: uuid.UUID, ctx: VendorCtx) -> None:
    compliance.withdraw(ctx.db, ctx.principal, document_id)


@router.get("/vendors/relationships/{relationship_id}/documents")
def buyer_documents(relationship_id: uuid.UUID, ctx: BuyerView) -> list[dict[str, Any]]:
    return compliance.buyer_documents(ctx.db, ctx.principal, relationship_id)


@router.post("/vendors/relationships/{relationship_id}/documents/{document_id}/link")
def buyer_document_link(
    relationship_id: uuid.UUID, document_id: uuid.UUID, ctx: BuyerView
) -> dict[str, str]:
    return compliance.buyer_link(ctx.db, ctx.principal, relationship_id, document_id)


@router.post("/vendors/relationships/{relationship_id}/documents/{document_id}/{action}")
def review_document(
    relationship_id: uuid.UUID,
    document_id: uuid.UUID,
    action: Literal["accept", "reject"],
    body: Decision,
    ctx: BuyerCheck,
) -> dict[str, str]:
    """Step 1: accept or reject one of the vendor's documents for this company."""
    decision = compliance.review(
        ctx.db, ctx.principal, relationship_id, document_id, action=action, reason=body.reason
    )
    return {"status": decision}


# -- certificates about to expire (founder, V10) ------------------------------------------


class AlertSettingsIn(BaseModel):
    model_config = {"extra": "forbid"}
    roles: list[str] = Field(default_factory=list, max_length=20)
    users: list[uuid.UUID] = Field(default_factory=list, max_length=50)


@router.get("/vendors/me/expiring-documents")
def my_expiring_documents(ctx: VendorCtx) -> list[dict[str, Any]]:
    """The vendor's own documents that expire within a month, or already have."""
    return expiry.own_expiring(ctx.db, ctx.principal)


@router.get("/vendors/expiring-documents")
def expiring_documents(ctx: BuyerView) -> list[dict[str, Any]]:
    """Documents of this company's vendors that expire within a month, or already have."""
    return expiry.company_expiring(ctx.db)


@router.get("/vendors/alert-settings")
def alert_settings(ctx: BuyerView) -> dict[str, Any]:
    """Who at the company is alerted about expiring vendor certificates."""
    return expiry.settings(ctx.db)


@router.put("/vendors/alert-settings")
def set_alert_settings(body: AlertSettingsIn, ctx: BuyerManage) -> dict[str, Any]:
    return expiry.set_settings(ctx.db, ctx.principal, roles=body.roles, users=body.users)
