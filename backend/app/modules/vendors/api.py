"""Vendor endpoints: self-registration, the vendor's own profile and buyer relationships,
the buyer's Vendor Management screen (screen 06) and platform verification (Layer A)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, EmailStr, Field

from app.core.errors import Forbidden, NotAvailable
from app.core.http import ContextDep, RequestContext, requires_platform
from app.core.principal import OrgKind
from app.modules.vendors import bank, compliance, dashboard, service
from app.modules.vendors.public import CAPABILITY
from app.platform.documents.public import InvalidDocument
from app.platform.entitlements.public import requires
from app.platform.identity.public import InvalidInput
from app.platform.organisations.public import InvalidIdentifier

router = APIRouter(tags=["vendors"])

BuyerView = Annotated[RequestContext, Depends(requires(CAPABILITY, "vendors.view"))]
BuyerManage = Annotated[RequestContext, Depends(requires(CAPABILITY, "vendors.manage"))]
BuyerApprove = Annotated[
    RequestContext, Depends(requires(CAPABILITY, "vendors.relationship.approve"))
]
BuyerBank = Annotated[RequestContext, Depends(requires(CAPABILITY, "vendors.bank.view"))]
PlatformVerify = Annotated[RequestContext, Depends(requires_platform("vendors.verify"))]


def _vendor(ctx: ContextDep) -> RequestContext:
    """Vendor-side routes: vendor organisations only (others get 404), then permission."""
    if ctx.principal.org_kind is not OrgKind.VENDOR:
        raise NotAvailable()
    if "vendors.profile.manage" not in ctx.principal.permissions:
        raise Forbidden()
    return ctx


VendorCtx = Annotated[RequestContext, Depends(_vendor)]

VendorKind = Literal["material_supplier", "service_provider", "both"]
VendorType = Literal["manufacturer", "trader", "stockist", "fabricator", "distributor"]
Category = Annotated[str, Field(min_length=1, max_length=60)]
Categories = Annotated[list[Category], Field(max_length=30)]
Certificates = Annotated[list[Annotated[str, Field(max_length=200)]], Field(max_length=30)]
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


class VendorRegistration(BaseModel):
    model_config = {"extra": "forbid"}
    signup_ticket: str = Field(min_length=20, max_length=200)
    full_name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=256)
    vendor: VendorIn


class Registered(BaseModel):
    org_id: uuid.UUID
    user_id: uuid.UUID
    verification_status: Literal["pending_verification"] = "pending_verification"
    message: str = (
        "Registration received. GoXL will verify your GSTIN, PAN and documents; buyers can "
        "work with you once you are verified and they approve you."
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


@router.get("/vendors/me/verification")
def my_verification(ctx: VendorCtx) -> dict[str, Any]:
    profile = service.own_profile(ctx.db, ctx.principal)
    return {
        "verification_status": profile["verification_status"],
        "reason": profile["verification_reason"],
        "verified_at": profile["verified_at"],
        "history": service.own_verification_history(ctx.db, ctx.principal),
    }


@router.get("/vendors/me/relationships")
def my_relationships(ctx: VendorCtx) -> list[dict[str, Any]]:
    return service.own_relationships(ctx.db, ctx.principal)


@router.post("/vendors/me/relationships/{relationship_id}/{action}")
def answer(
    relationship_id: uuid.UUID,
    action: Literal["accept", "decline", "respond"],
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
    verification_status: str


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


class Decision(BaseModel):
    model_config = {"extra": "forbid"}
    reason: Reason = None


RelStatus = Literal[
    "invited",
    "pending_approval",
    "approved",
    "info_requested",
    "rejected",
    "suspended",
    "inactive",
]


@router.get("/vendors/directory", response_model=list[Card])
def search_directory(
    ctx: BuyerView,
    q: Annotated[str | None, Query(max_length=100)] = None,
    gstin: Annotated[str | None, Query(min_length=15, max_length=15)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> list[dict[str, Any]]:
    return service.directory(ctx.db, search=q, gstin=gstin, limit=limit)


@router.get("/vendors/relationships")
def relationships(ctx: BuyerView, status: RelStatus | None = None) -> list[dict[str, Any]]:
    return service.list_relationships(ctx.db, status)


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


@router.post("/vendors/relationships/{relationship_id}/{action}")
def decide(
    relationship_id: uuid.UUID,
    action: Literal["approve", "reject", "request_info", "suspend", "reinstate", "deactivate"],
    body: Decision,
    ctx: BuyerApprove,
) -> dict[str, str]:
    status = service.decide(
        ctx.db, ctx.principal, relationship_id=relationship_id, action=action, reason=body.reason
    )
    return {"status": status}


# -- platform: global verification (Layer A) ------------------------------------------------


class PlatformVendor(BaseModel):
    org_id: uuid.UUID
    display_name: str
    gstin: str
    pan: str | None
    city: str | None
    state: str | None
    vendor_kind: str
    vendor_type: str | None
    product_categories: list[str]
    service_categories: list[str]
    verification_status: str
    created_at: datetime


LayerAStatus = Literal["pending_verification", "approved", "suspended", "blacklisted"]


@router.get("/platform/vendors", response_model=list[PlatformVendor])
def platform_vendors(
    ctx: PlatformVerify, status: LayerAStatus | None = None
) -> list[dict[str, Any]]:
    return service.platform_list(ctx.db, status)


@router.get("/platform/vendors/{vendor_org_id}")
def platform_vendor(vendor_org_id: uuid.UUID, ctx: PlatformVerify) -> dict[str, Any]:
    return service.platform_get(ctx.db, vendor_org_id)


@router.post("/platform/vendors/{vendor_org_id}/{action}")
def verify(
    vendor_org_id: uuid.UUID,
    action: Literal["approve", "suspend", "reinstate", "blacklist"],
    body: Decision,
    ctx: PlatformVerify,
) -> dict[str, str]:
    status = service.change_verification(
        ctx.db, ctx.principal, vendor_org_id=vendor_org_id, action=action, reason=body.reason
    )
    return {"verification_status": status}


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


@router.get("/platform/vendors/{vendor_org_id}/bank-accounts")
def platform_bank_accounts(vendor_org_id: uuid.UUID, ctx: PlatformVerify) -> list[dict[str, Any]]:
    return bank.platform_accounts(ctx.db, vendor_org_id)


@router.post("/platform/vendors/{vendor_org_id}/bank-accounts/{account_id}/reveal")
def platform_reveal(
    vendor_org_id: uuid.UUID,
    account_id: uuid.UUID,
    body: RevealIn,
    response: Response,
    ctx: PlatformVerify,
) -> dict[str, Any]:
    _no_store(response)
    return bank.platform_reveal(ctx.db, ctx.principal, vendor_org_id, account_id, body.reason)


@router.post("/platform/vendors/{vendor_org_id}/bank-accounts/{account_id}/{action}")
def platform_bank_decision(
    vendor_org_id: uuid.UUID,
    account_id: uuid.UUID,
    action: Literal["verify", "reject"],
    body: Decision,
    ctx: PlatformVerify,
) -> dict[str, str]:
    status = bank.platform_decide(
        ctx.db, ctx.principal, vendor_org_id, account_id, action=action, reason=body.reason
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
    return compliance.buyer_documents(ctx.db, relationship_id)


@router.post("/vendors/relationships/{relationship_id}/documents/{document_id}/link")
def buyer_document_link(
    relationship_id: uuid.UUID, document_id: uuid.UUID, ctx: BuyerView
) -> dict[str, str]:
    return compliance.buyer_link(ctx.db, ctx.principal, relationship_id, document_id)


@router.get("/platform/vendors/{vendor_org_id}/documents")
def platform_documents(vendor_org_id: uuid.UUID, ctx: PlatformVerify) -> list[dict[str, Any]]:
    return compliance.platform_documents(ctx.db, vendor_org_id)


@router.post("/platform/vendors/{vendor_org_id}/documents/{document_id}/link")
def platform_document_link(
    vendor_org_id: uuid.UUID, document_id: uuid.UUID, ctx: PlatformVerify
) -> dict[str, str]:
    return compliance.platform_link(ctx.db, ctx.principal, vendor_org_id, document_id)


@router.post("/platform/vendors/{vendor_org_id}/documents/{document_id}/{action}")
def review_document(
    vendor_org_id: uuid.UUID,
    document_id: uuid.UUID,
    action: Literal["accept", "reject"],
    body: Decision,
    ctx: PlatformVerify,
) -> dict[str, str]:
    status = compliance.review(
        ctx.db, ctx.principal, vendor_org_id, document_id, action=action, reason=body.reason
    )
    return {"status": status}
