"""Public interface of the vendors module — contract X1 (workstream-contracts.md).

Procurement eligibility = the company has approved the vendor (both steps done: checked
and finally approved, ADR-0016). Callers (rfq, quotations, purchase_orders) must re-check it
at every step — RFQ invitation, quotation, award, PO issue — because the company can
suspend a vendor at any time. Both functions run in the buyer's own
tenant context; row-level security means another buyer's relationships are never seen.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.modules.vendors import bank
from app.modules.vendors.bank import PaymentAccount
from app.modules.vendors.opening import opening_records, with_opening
from app.modules.vendors.score import BANDS as SCORE_BANDS
from app.modules.vendors.score import WEIGHTS as SCORE_WEIGHTS
from app.modules.vendors.score import band as score_band
from app.modules.vendors.score import card as score_card
from app.platform.entitlements.public import ensure_available

__all__ = [
    "CAPABILITY",
    "SCORE_BANDS",
    "SCORE_WEIGHTS",
    "PartyRef",
    "PaymentAccount",
    "VendorRef",
    "approved_companies",
    "companies_of_vendor",
    "eligible_vendors",
    "gstin_status",
    "is_eligible",
    "opening_records",
    "own_letterhead",
    "party_refs",
    "payment_account",
    "score_band",
    "score_card",
    "with_opening",
]

CAPABILITY = "vendors.management"

_ELIGIBLE = (
    " FROM buyer_vendor_relationships r JOIN vendor_profiles p ON p.org_id = r.vendor_org_id"
    " WHERE r.org_id = :buyer AND r.status = 'approved'"
)


@dataclass(frozen=True)
class VendorRef:
    vendor_org_id: uuid.UUID
    name: str
    city: str | None
    state: str | None
    vendor_type: str | None  # manufacturer, trader, stockist, fabricator, distributor
    operating_states: tuple[str, ...]
    categories: tuple[str, ...]  # vendor's own categories plus those this buyer assigned


def is_eligible(db: Session, buyer_org_id: uuid.UUID, vendor_org_id: uuid.UUID) -> bool:
    ensure_available(db, buyer_org_id, CAPABILITY)
    return bool(
        db.scalar(
            text(f"SELECT EXISTS (SELECT 1{_ELIGIBLE} AND r.vendor_org_id = :v)"),
            {"buyer": buyer_org_id, "v": vendor_org_id},
        )
    )


def eligible_vendors(
    db: Session, buyer_org_id: uuid.UUID, category_codes: Iterable[str] = ()
) -> list[VendorRef]:
    """Eligible vendors of this buyer, optionally only those offering any of the given
    categories (matched case-insensitively). Suspended vendors are never returned (BR-103)."""
    ensure_available(db, buyer_org_id, CAPABILITY)
    wanted = sorted({" ".join(c.split()).lower() for c in category_codes if c.strip()})
    rows = db.execute(
        text(
            "SELECT p.org_id, p.display_name, p.city, p.state, p.vendor_type, p.operating_states,"
            " p.product_categories || p.service_categories || r.categories AS cats"
            f"{_ELIGIBLE}"
            " AND (cardinality(CAST(:wanted AS text[])) = 0"
            "  OR (p.product_categories || p.service_categories || r.categories)"
            "     && CAST(:wanted AS text[]))"
            " ORDER BY p.display_name"
        ),
        {"buyer": buyer_org_id, "wanted": wanted},
    ).all()
    return [
        VendorRef(
            vendor_org_id=r.org_id,
            name=r.display_name,
            city=r.city,
            state=r.state,
            vendor_type=r.vendor_type,
            operating_states=tuple(r.operating_states or ()),
            categories=tuple(dict.fromkeys(r.cats)),
        )
        for r in rows
    ]


def payment_account(
    db: Session,
    buyer_org_id: uuid.UUID,
    vendor_org_id: uuid.UUID,
    *,
    actor_user_id: uuid.UUID,
    purpose: str,
) -> PaymentAccount | None:
    """For payables: the vendor's primary bank account as verified by THIS company, or
    None when payment must be held (no such account, or the vendor is not approved).
    Each call is audited in the buyer's log. The caller checks its own permission."""
    ensure_available(db, buyer_org_id, CAPABILITY)
    return bank.payment_account(
        db,
        buyer_org_id=buyer_org_id,
        vendor_org_id=vendor_org_id,
        actor_user_id=actor_user_id,
        purpose=purpose,
    )


@dataclass(frozen=True)
class PartyRef:
    """A vendor as this company knows it, for ledgers and payments."""

    vendor_org_id: uuid.UUID
    name: str
    vendor_code: str | None
    gstin: str
    status: str  # this company's relationship status
    city: str | None = None
    vendor_type: str | None = None  # manufacturer, trader, service provider…


def party_refs(
    db: Session, buyer_org_id: uuid.UUID, vendor_org_ids: Iterable[uuid.UUID] | None = None
) -> dict[uuid.UUID, PartyRef]:
    """This company's vendors (any relationship status), optionally only the given ones.
    Buyer tenant context."""
    ensure_available(db, buyer_org_id, CAPABILITY)
    ids = None if vendor_org_ids is None else list(vendor_org_ids)
    rows = db.execute(
        text(
            "SELECT r.vendor_org_id, p.display_name, r.vendor_code, p.gstin, r.status, p.city,"
            " p.vendor_type FROM buyer_vendor_relationships r JOIN vendor_profiles p"
            " ON p.org_id = r.vendor_org_id WHERE r.org_id = :buyer"
            " AND (CAST(:ids AS uuid[]) IS NULL OR r.vendor_org_id = ANY (CAST(:ids AS uuid[])))"
        ),
        {"buyer": buyer_org_id, "ids": ids},
    ).all()
    return {
        r.vendor_org_id: PartyRef(
            r.vendor_org_id, r.display_name, r.vendor_code, r.gstin, r.status, r.city, r.vendor_type
        )
        for r in rows
    }


def companies_of_vendor(db: Session) -> dict[uuid.UUID, str]:
    """Vendor tenant context: the companies this vendor works with (has accepted or been
    approved by), id -> company name."""
    rows = db.execute(
        text(
            "SELECT org_id, buyer_name FROM buyer_vendor_relationships"
            " WHERE vendor_org_id = app_current_org()"
            " AND status NOT IN ('invited', 'applied')"
        )
    ).all()
    return {r.org_id: r.buyer_name for r in rows}


def approved_companies(db: Session) -> dict[uuid.UUID, str]:
    """Vendor tenant context: the companies that have **approved** this vendor right now,
    id -> company name. A suspended, blacklisted or not-yet-approved relationship is left
    out, so the portal shows such a company's RFQs to nobody (R-103, R-205)."""
    rows = db.execute(
        text(
            "SELECT org_id, buyer_name FROM buyer_vendor_relationships"
            " WHERE vendor_org_id = app_current_org() AND status = 'approved'"
        )
    ).all()
    return {r.org_id: r.buyer_name for r in rows}


def gstin_status(db: Session, vendor_org_id: uuid.UUID) -> str | None:
    """The vendor's GSTIN registration status from its latest GSTIN check by a real
    provider ("active", "cancelled", "suspended", ...), or None when not known."""
    from app.modules.vendors import tax_check

    latest = tax_check.latest(db, vendor_org_id)
    if latest is None or latest.get("simulated"):
        return None
    status = latest.get("gstin_status")
    return str(status).lower() if status else None


def own_letterhead(db: Session) -> dict[str, Any]:
    """Vendor tenant context: the signed-in vendor's own name, address, GSTIN, PAN and
    contact, for documents it issues (the Vendor Portal's quotation PDF)."""
    row = (
        db.execute(
            text(
                "SELECT display_name AS name, address, city, state, gstin, pan,"
                " contact_name, contact_email, contact_phone"
                " FROM vendor_profiles WHERE org_id = app_current_org()"
            )
        )
        .mappings()
        .first()
    )
    return dict(row) if row else {}
