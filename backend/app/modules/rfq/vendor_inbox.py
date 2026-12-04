"""The vendor's side of an RFQ: what was released to it. Read only.

Used by the Vendor Portal (Aarya), which owns the vendor's screens; this module keeps the
data (ownership register: "Vendor Portal: RFQs and quotes — Aarya + Ayush").
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session


def invitations_for_vendor(db: Session) -> list[dict[str, Any]]:
    """Vendor tenant context only (the database function refuses any other): every RFQ
    released to the signed-in vendor, newest first, across the companies it works with.
    `company_org_id` says whose RFQ it is; the other vendors invited are never returned."""
    rows = db.execute(text("SELECT * FROM rfq_invitations_for_vendor()")).mappings()
    return [dict(r) for r in rows]
