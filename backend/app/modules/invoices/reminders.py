"""Invoice problem reminders for the Notification Center (prototype `invoice_issue`).

An invoice the three-way match holds as a mismatch: Accounts is told why, and the vendor is
told that it needs attention - never what the company's own checks found, which the vendor's
screens do not show either. An invoice on GST hold has its own reminder (`gst_risk`).
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.modules.invoices.service import CAPABILITY
from app.modules.vendors.public import party_refs
from app.platform.entitlements.public import is_available
from app.platform.notifications.public import (
    Recipient,
    ReminderEvent,
    ScanContext,
    register_source,
)
from app.platform.organisations.public import get_name

ACCOUNTS = Recipient("role", "accounts_finance", "Accounts / Finance")


def _reminders(db: Session, ctx: ScanContext) -> Sequence[ReminderEvent]:
    if "invoice_issue" not in ctx.kinds or not is_available(db, ctx.org_id, CAPABILITY):
        return []
    rows = db.execute(
        text(
            "SELECT id, invoice_no, po_number, vendor_org_id, match_issues, due_date"
            " FROM purchase_invoices WHERE status = 'mismatch' ORDER BY submitted_at"
        )
    ).all()
    refs = party_refs(db, ctx.org_id, {r.vendor_org_id for r in rows})
    company = get_name(db, ctx.org_id)
    out = []
    for r in rows:
        ref = refs.get(r.vendor_org_id)
        issues = "; ".join(r.match_issues or []) or "it does not match the order and receipts"
        out.append(
            ReminderEvent(
                kind="invoice_issue",
                key=f"invoice_issue:{r.id}",
                title=f"Invoice {r.invoice_no} is on hold",
                message=f"Invoice {r.invoice_no} from {ref.name if ref else 'the vendor'} on"
                f" {r.po_number}: {issues}. Correct it with the vendor, or override it with a"
                " reason.",
                recipients=(ACCOUNTS,),
                priority="high",
                due_date=r.due_date,
                reference=r.invoice_no,
            )
        )
        if ref is None or ref.status != "approved":
            continue
        out.append(
            ReminderEvent(
                kind="invoice_issue",
                key=f"invoice_issue:{r.id}:vendor",
                title=f"Your invoice {r.invoice_no} needs attention",
                message=f"{company} could not match your invoice {r.invoice_no} with"
                f" {r.po_number} and the goods received. Please check its quantity and rate,"
                " and contact the company.",
                recipients=(Recipient("vendor", str(r.vendor_org_id), ref.name),),
                priority="high",
                due_date=r.due_date,
                reference=r.invoice_no,
                channels=("inapp", "email"),
            )
        )
    return out


register_source("invoices", ("invoice_issue",), _reminders)
