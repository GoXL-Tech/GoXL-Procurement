"""Public interface of the vendors module — contract X1 (workstream-contracts.md).

Procurement eligibility = platform-verified (Layer A approved) AND approved by this buyer
(Layer B approved). Callers (rfq, quotations, purchase_orders) must re-check it at every
step — RFQ invitation, quotation, award, PO issue — because either layer can change at any
time (ADR-0004). Both functions run in the buyer's own tenant context; row-level security
means another buyer's relationships are never seen.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.modules.vendors import bank
from app.modules.vendors.bank import PaymentAccount
from app.platform.entitlements.public import ensure_available

__all__ = [
    "CAPABILITY",
    "PaymentAccount",
    "VendorRef",
    "eligible_vendors",
    "is_eligible",
    "payment_account",
]

CAPABILITY = "vendors.management"

_ELIGIBLE = (
    " FROM buyer_vendor_relationships r JOIN vendor_profiles p ON p.org_id = r.vendor_org_id"
    " WHERE r.org_id = :buyer AND r.status = 'approved' AND p.verification_status = 'approved'"
)


@dataclass(frozen=True)
class VendorRef:
    vendor_org_id: uuid.UUID
    name: str
    city: str | None
    state: str | None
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
    categories (matched case-insensitively). Suspended and blacklisted vendors are never
    returned (BR-103)."""
    ensure_available(db, buyer_org_id, CAPABILITY)
    wanted = sorted({" ".join(c.split()).lower() for c in category_codes if c.strip()})
    rows = db.execute(
        text(
            "SELECT p.org_id, p.display_name, p.city, p.state,"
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
    """For payables: the vendor's verified primary bank account, or None when payment must
    be held (no verified primary account, or the buyer has not approved the vendor).
    Each call is audited in the buyer's log. The caller checks its own permission."""
    ensure_available(db, buyer_org_id, CAPABILITY)
    return bank.payment_account(
        db,
        buyer_org_id=buyer_org_id,
        vendor_org_id=vendor_org_id,
        actor_user_id=actor_user_id,
        purpose=purpose,
    )
