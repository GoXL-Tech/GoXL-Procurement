"""Vendor Portal (journey PDF screen 14, prototype "RFQs & quotations" tab and dashboard).

The vendor's own screens. This module keeps no data of its own: the RFQs are the `rfq`
module's, the relationships are `vendors`'. It only decides what a signed-in vendor may see:

* only RFQs **released** to this vendor (never a draft or one pending release);
* only from a company that has **approved** this vendor right now — a suspended or
  blacklisted vendor sees none of that company's RFQs (R-103, R-205);
* each RFQ labelled with its own company, so a vendor working for several companies never
  mixes them up (R-104); the other vendors invited are never shown.

"My quotation" is unknown until the `quotations` module exists (contract X2, Ayush): it is
None here, never a made-up "not submitted".
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core.errors import NotAvailable
from app.modules.rfq.public import invitations_for_vendor
from app.modules.vendors.public import approved_companies

MODULE = "vendor_portal"
CAPABILITY = "vendor_portal.core"
IST = ZoneInfo("Asia/Kolkata")
CLOSING_SOON_DAYS = 2


def today() -> dt.date:
    return dt.datetime.now(IST).date()


def _view(row: dict[str, Any], company_name: str, on: dt.date) -> dict[str, Any]:
    deadline: dt.date = row["quotation_deadline"]
    accepting = row["status"] == "open" and deadline >= on
    quantity: Decimal = row["quantity"]
    return {
        "id": row["id"],
        "number": row["number"],
        "company_org_id": row["company_org_id"],
        "company_name": company_name,
        "description": row["description"],
        "category": row["category"],
        "quantity": str(quantity),
        "uom": row["uom"],
        "required_by": row["required_by"],
        "quotation_deadline": deadline,
        "commercial_terms": row["commercial_terms"],
        "issued_at": row["released_at"],
        "status": row["status"],
        # open, but the deadline has gone: the company has not closed it yet
        "deadline_passed": row["status"] == "open" and deadline < on,
        "accepting_quotes": accepting,
        "days_left": (deadline - on).days if accepting else None,
        "reminded_at": row["reminded_at"],
        "closed_at": row["closed_at"],
        "my_quotation": None,  # the quotations module (Ayush, X2) is not built yet
    }


def invitations(
    db: Session,
    *,
    status: str | None = None,
    company_org_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    """The "RFQs & quotations" tab. Vendor tenant context. `status`: "open" (still
    accepting quotes), "closed" (closed, or open with the deadline gone)."""
    companies = approved_companies(db)
    on = today()
    rows = [
        _view(r, companies[r["company_org_id"]], on)
        for r in invitations_for_vendor(db)
        if r["company_org_id"] in companies
    ]
    if company_org_id is not None:
        rows = [r for r in rows if r["company_org_id"] == company_org_id]
    if status == "open":
        rows = [r for r in rows if r["accepting_quotes"]]
    elif status == "closed":
        rows = [r for r in rows if not r["accepting_quotes"]]
    return rows


def invitation(db: Session, rfq_id: uuid.UUID) -> dict[str, Any]:
    """One RFQ. Not released to this vendor, or from a company that no longer approves it:
    404, never 403, so the vendor cannot learn that it exists."""
    for row in invitations(db):
        if row["id"] == rfq_id:
            return row
    raise NotAvailable()


def dashboard(db: Session) -> dict[str, Any]:
    """The RFQ boxes of the vendor dashboard and its "Action required" list."""
    rows = invitations(db)
    accepting = [r for r in rows if r["accepting_quotes"]]
    actions = []
    for r in sorted(accepting, key=lambda x: (x["quotation_deadline"], x["number"])):
        reminded = r["reminded_at"] is not None
        actions.append(
            {
                "kind": "rfq_reminder" if reminded else "rfq_new",
                "title": f"{'Reminder' if reminded else 'New RFQ'} {r['number']}",
                "detail": f"{r['company_name']} · {r['description']} · quote by "
                f"{r['quotation_deadline'].strftime('%d %b %Y')}",
                "rfq_id": r["id"],
                "link_path": f"/portal/rfqs/{r['id']}",
            }
        )
    return {
        # Until quotations exist, every RFQ still accepting quotes is waiting for one.
        "new_rfq_invitations": len(accepting),
        "open_rfqs": sum(1 for r in rows if r["status"] == "open"),
        "closing_soon": sum(1 for r in accepting if r["days_left"] <= CLOSING_SOON_DAYS),
        "quotations_submitted": None,  # needs the quotations module (X2)
        "companies": len({r["company_org_id"] for r in rows}),
        "action_required": actions,
    }
