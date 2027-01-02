"""How a vendor had performed before this system was used, typed in once per vendor.

A vendor with one order here would otherwise be judged on that order alone. The record
stands until the vendor has had `OWN_RECORD` orders in this system; then the system's own
figures take over (`with_opening`).
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.modules.vendors import score
from app.modules.vendors.service import get_relationship
from app.platform.audit.public import record

OWN_RECORD = 5
FIELDS = ("orders", "price_pct", "delivery_pct", "quality_pct", "terms_pct", "on_time_pct")


def opening_records(db: Session) -> dict[str, dict[str, int]]:
    """By vendor organisation id, for the company of this transaction."""
    rows = db.execute(
        text(f"SELECT vendor_org_id, {', '.join(FIELDS)} FROM vendor_opening_records")  # noqa: S608
    )
    return {str(r.vendor_org_id): {f: getattr(r, f) for f in FIELDS} for r in rows}


def set_opening_record(
    db: Session, actor: Principal, relationship_id: uuid.UUID, fields: dict[str, int]
) -> dict[str, int]:
    vendor = get_relationship(db, relationship_id)["vendor_org_id"]
    db.execute(
        text(
            f"INSERT INTO vendor_opening_records (org_id, vendor_org_id, {', '.join(FIELDS)},"  # noqa: S608
            f" updated_by) VALUES (:o, :v, {', '.join(':' + f for f in FIELDS)}, :u)"
            " ON CONFLICT (org_id, vendor_org_id) DO UPDATE SET"
            f" {', '.join(f'{f} = excluded.{f}' for f in FIELDS)},"
            " updated_by = excluded.updated_by, updated_at = now()"
        ),
        {**fields, "o": actor.org_id, "v": vendor, "u": actor.user_id},
    )
    record(
        db,
        org_id=actor.org_id,
        action="vendors.opening_record_set",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="vendor_relationship",
        subject_id=str(relationship_id),
        data=dict(fields),
    )
    return opening_records(db)[str(vendor)]


def with_opening(card: dict[str, Any], opening: dict[str, int] | None) -> dict[str, Any]:
    """A score card, with the vendor's earlier record while the system has too few orders."""
    if opening is None or card["orders"] >= OWN_RECORD:
        return card
    parts: dict[str, Decimal | None] = {
        part: Decimal(opening[f"{part}_pct"]) for part in score.WEIGHTS
    }
    return {
        **card,
        "orders": card["orders"] + opening["orders"],
        "score": score.overall(parts),
        "price_pct": str(opening["price_pct"]),
        "delivery_pct": str(opening["delivery_pct"]),
        "on_time_pct": str(opening["on_time_pct"]),
        "quality_pct": str(opening["quality_pct"]),
        "terms_pct": str(opening["terms_pct"]),
    }
