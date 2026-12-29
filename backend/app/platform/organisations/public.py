"""Public interface of the organisations module."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import NamedTuple

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.platform.organisations.models import Organisation
from app.platform.organisations.validation import (
    InvalidIdentifier,
    normalise_ids,
    suggest_company_size,
)

__all__ = [
    "BUSINESS_MODELS",
    "CompanyProfile",
    "InvalidIdentifier",
    "OrgStatus",
    "ReleaseRule",
    "SourcingRules",
    "activate",
    "active_buyer_ids",
    "business_model",
    "create_registered_organisation",
    "find_buyer_by_gstin",
    "get_kind",
    "get_name",
    "get_status",
    "gst_settings",
    "hidden_modules",
    "match_tolerance_bp",
    "platform_org_id",
    "release_rule",
    "rule_preset",
    "sourcing_rules",
    "stock_guard",
    "suggest_company_size",
]

BUSINESS_MODELS = ("epc", "civil", "manufacturer", "general_contractor")
COMPANY_SIZES = ("small", "medium", "large")


class OrgStatus(StrEnum):
    PENDING_ACTIVATION = "pending_activation"
    ACTIVE = "active"
    SUSPENDED = "suspended"


@dataclass(frozen=True)
class CompanyProfile:
    """Wizard step 2 fields (screen 2, JM p.7)."""

    legal_name: str
    business_model: str | None = None  # buyers only; vendor organisations have none
    gstin: str | None = None
    pan: str | None = None
    cin: str | None = None
    address: str | None = None
    city: str | None = None
    state: str | None = None
    employees: int | None = None
    purchase_team_size: int | None = None
    sites: int | None = None
    contact_name: str | None = None
    contact_email: str | None = None
    contact_phone: str | None = None
    company_size: str | None = None


def get_status(db: Session, org_id: uuid.UUID) -> OrgStatus | None:
    """Status of an organisation visible in the current tenant context, else None."""
    status = db.scalar(select(Organisation.status).where(Organisation.id == org_id))
    return OrgStatus(status) if status else None


def platform_org_id(db: Session) -> uuid.UUID | None:
    """The provider (platform) organisation. Platform context only (the scheduler)."""
    return db.scalar(select(Organisation.id).where(Organisation.kind == "platform"))


def active_buyer_ids(db: Session) -> list[uuid.UUID]:
    """Every active buying company, oldest first. Platform context only (the scheduler
    runs a company job once for each)."""
    return list(
        db.scalars(
            select(Organisation.id)
            .where(Organisation.kind == "buyer", Organisation.status == "active")
            .order_by(Organisation.created_at, Organisation.id)
        )
    )


def get_kind(db: Session, org_id: uuid.UUID) -> str | None:
    return db.scalar(select(Organisation.kind).where(Organisation.id == org_id))


def get_name(db: Session, org_id: uuid.UUID) -> str | None:
    """Name of an organisation visible in the current tenant context (normally the
    caller's own organisation), else None."""
    return db.scalar(select(Organisation.name).where(Organisation.id == org_id))


def gst_settings(db: Session, org_id: uuid.UUID) -> tuple[str | None, bool]:
    """(the company's own GSTIN, whether its "GST hold" rule is on). Own organisation."""
    gstin = db.execute(
        text("SELECT gstin FROM organisation_profiles WHERE org_id = :o"), {"o": org_id}
    ).scalar()
    hold = db.execute(
        text("SELECT gst_hold_enabled FROM organisation_settings WHERE org_id = :o"),
        {"o": org_id},
    ).scalar()
    return (str(gstin) if gstin else None), (True if hold is None else bool(hold))


class SourcingRules(NamedTuple):
    """The two company rules that govern an award (BR-307, BR-308)."""

    min_quotations: int
    non_l1_reason_required: bool


def sourcing_rules(db: Session, org_id: uuid.UUID) -> SourcingRules:
    """How many quotations this company compares before an award, and whether awarding
    anyone other than L1 needs a written reason. Own organisation.

    A company with no settings row yet gets the documented defaults rather than an error,
    so sourcing is never blocked by configuration that has not been touched.
    """
    row = db.execute(
        text(
            "SELECT min_quotations, non_l1_reason_required FROM organisation_settings"
            " WHERE org_id = :o"
        ),
        {"o": org_id},
    ).one_or_none()
    if row is None:
        return SourcingRules(min_quotations=2, non_l1_reason_required=True)
    return SourcingRules(
        min_quotations=int(row.min_quotations),
        non_l1_reason_required=bool(row.non_l1_reason_required),
    )


class ReleaseRule(NamedTuple):
    """How this company decides when an RFQ has to go out (BRG-C3)."""

    buffer_days: int | None
    due_soon_days: int | None


def release_rule(db: Session, org_id: uuid.UUID) -> ReleaseRule:
    """The head-start this company wants before a vendor's lead time, and how near "due
    soon" is. Both are the Super Admin's to set, and **null until they do** - the planner
    then shows the plain subtraction and says that is what it is, rather than inventing a
    buffer of its own.
    """
    row = db.execute(
        text(
            "SELECT rfq_buffer_days, plan_due_soon_days FROM organisation_settings"
            " WHERE org_id = :o"
        ),
        {"o": org_id},
    ).one_or_none()
    if row is None:
        return ReleaseRule(None, None)
    return ReleaseRule(
        buffer_days=None if row.rfq_buffer_days is None else int(row.rfq_buffer_days),
        due_soon_days=None if row.plan_due_soon_days is None else int(row.plan_due_soon_days),
    )


def stock_guard(db: Session, org_id: uuid.UUID) -> str | None:
    """How strictly this company guards against buying what it already holds (BR-203).

    `"warn"`: tell the raiser and record their reason. `"block"`: refuse the requisition
    unless they give one. `None`: the guard is off - the company turned it off, or has no
    settings row yet - and nothing is checked. The founder's presets set it (Simple and
    Small warn, Mid-size and Large block); a company may change it on Organisation Setup.
    """
    row = db.execute(
        text("SELECT stock_guard FROM organisation_settings WHERE org_id = :o"),
        {"o": org_id},
    ).one_or_none()
    return str(row.stock_guard) if row is not None and row.stock_guard else None


def find_buyer_by_gstin(db: Session, gstin: str) -> tuple[uuid.UUID, str] | None:
    """(id, name) of the active buyer company with this GSTIN. Vendor context only."""
    row = db.execute(
        text("SELECT org_id, name FROM organisations_find_buyer(:g)"), {"g": gstin}
    ).first()
    return (row.org_id, row.name) if row else None


def hidden_modules(db: Session, org_id: uuid.UUID) -> set[str]:
    """Modules the organisation's business-model profile hides (configuration layer)."""
    rows = db.execute(
        text(
            "SELECT p.hidden_modules FROM organisation_settings s"
            " JOIN business_model_profiles p ON p.code = s.business_model"
            " WHERE s.org_id = :o"
        ),
        {"o": org_id},
    ).scalar()
    return set(rows or [])


def business_model(db: Session, org_id: uuid.UUID) -> str | None:
    """The company's business type (epc, civil, manufacturer, general_contractor), or None.
    Own organisation."""
    value = db.scalar(
        text("SELECT business_model FROM organisation_settings WHERE org_id = :o"), {"o": org_id}
    )
    return str(value) if value is not None else None


def rule_preset(db: Session, org_id: uuid.UUID) -> str | None:
    """The rule preset the company applied (simple, small_business, mid_size,
    large_enterprise), or None."""
    value = db.scalar(
        text("SELECT rule_preset FROM organisation_settings WHERE org_id = :o"), {"o": org_id}
    )
    return str(value) if value is not None else None


DEFAULT_MATCH_TOLERANCE_BP = 200  # the "Simple flow" preset's 2 % (prototype default)


def match_tolerance_bp(db: Session, org_id: uuid.UUID) -> int:
    """The company's three-way match rate tolerance in basis points (BR-501): its own
    setting, else its rule preset's, else 2 %. Own organisation."""
    value = db.scalar(
        text(
            "SELECT coalesce(s.match_tolerance_bp, p.match_tolerance_bp)"
            " FROM organisation_settings s LEFT JOIN rule_presets p ON p.code = s.rule_preset"
            " WHERE s.org_id = :o"
        ),
        {"o": org_id},
    )
    return int(value) if value is not None else DEFAULT_MATCH_TOLERANCE_BP


def create_registered_organisation(db: Session, *, kind: str, profile: CompanyProfile) -> uuid.UUID:
    """Create a self-registered organisation (status pending_activation) with its profile
    and, for buyers, default settings. Switches the transaction into the new
    organisation's context.

    Vendor organisations (registered by the vendors module) have no business model and
    no buyer settings: rule presets, ladders and hidden modules do not apply to them.
    """
    from app.core.db import set_tenant_context
    from app.core.principal import OrgKind

    if kind == "buyer" and profile.business_model not in BUSINESS_MODELS:
        raise InvalidIdentifier(f"business type must be one of {', '.join(BUSINESS_MODELS)}")
    if profile.company_size is not None and profile.company_size not in COMPANY_SIZES:
        raise InvalidIdentifier("company size must be small, medium or large")
    gstin, pan, cin = normalise_ids(profile.gstin, profile.pan, profile.cin)
    org_id = uuid.uuid4()
    db.execute(
        text("SELECT organisations_register(:id, :kind, :name)"),
        {"id": org_id, "kind": kind, "name": profile.legal_name.strip()},
    )
    set_tenant_context(db, org_id=org_id, org_kind=OrgKind(kind), user_id=None)
    db.execute(
        text(
            "INSERT INTO organisation_profiles (org_id, org_kind, legal_name, gstin, pan, cin,"
            " address, city, state, employees, purchase_team_size, sites, contact_name,"
            " contact_email, contact_phone) VALUES (:o, :k, :n, :g, :p, :c, :addr, :city,"
            " :state, :emp, :team, :sites, :cn, :ce, :cp)"
        ),
        {
            "o": org_id,
            "k": kind,
            "n": profile.legal_name.strip(),
            "g": gstin,
            "p": pan,
            "c": cin,
            "addr": profile.address,
            "city": profile.city,
            "state": profile.state,
            "emp": profile.employees,
            "team": profile.purchase_team_size,
            "sites": profile.sites,
            "cn": profile.contact_name,
            "ce": profile.contact_email,
            "cp": profile.contact_phone,
        },
    )
    if kind != "buyer":
        return org_id
    suggested = suggest_company_size(profile.employees) if profile.employees is not None else None
    db.execute(
        text(
            "INSERT INTO organisation_settings (org_id, business_model, company_size,"
            " company_size_suggested) VALUES (:o, :bm, :size, :sugg)"
        ),
        {
            "o": org_id,
            "bm": profile.business_model,
            "size": profile.company_size or suggested,
            "sugg": suggested,
        },
    )
    return org_id


def activate(
    db: Session, *, org_id: uuid.UUID, actor: uuid.UUID, actor_org: uuid.UUID, reason: str | None
) -> OrgStatus:
    """pending_activation -> active (platform context). Used by onboarding, which first
    appoints the initial Super Admin in the same transaction."""
    from app.platform.organisations.service import change_status

    return change_status(
        db, org_id=org_id, action="activate", actor=actor, actor_org=actor_org, reason=reason
    )
