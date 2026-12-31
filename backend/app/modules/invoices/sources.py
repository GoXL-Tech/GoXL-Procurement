"""Purchase invoices as Bills & Payables and GST Verification see them.

Registered when the module is imported (the API module imports this file)."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.modules.invoices.service import MODULE, SUBJECT, accrual
from app.modules.payables.public import (
    GstInvoice,
    PendingBill,
    register_accrual_source,
    register_bill_source,
    register_gst_invoice_source,
)


def _pending_bills(db: Session) -> list[PendingBill]:
    """Every purchase invoice not yet paid (and not returned), due on its date + the
    order's credit days, for its total incl. GST."""
    rows = db.execute(
        text(
            "SELECT i.id, i.invoice_no, i.invoice_date, i.due_date, i.status, i.total_paise,"
            " i.vendor_org_id, i.project_id, i.po_number, (SELECT l.description FROM"
            " purchase_invoice_lines l WHERE l.invoice_id = i.id ORDER BY l.line_ref LIMIT 1)"
            " AS item FROM purchase_invoices i WHERE i.status NOT IN ('paid', 'returned')"
        )
    ).all()
    return [
        PendingBill(
            ref=r.invoice_no,
            kind="invoice",
            vendor_org_id=r.vendor_org_id,
            project_id=r.project_id,
            description=f"Purchase invoice - {r.item}"[:300],
            hsn_sac=None,
            amount_paise=r.total_paise,
            invoice_date=r.invoice_date,
            due_date=r.due_date,
            status=r.status,
            order_ref=r.po_number,
            record_id=r.id,
        )
        for r in rows
    ]


def _gst_invoices(db: Session) -> list[GstInvoice]:
    """Every purchase invoice not returned, for GST Verification (BR-504 holds)."""
    rows = db.execute(
        text(
            "SELECT i.id, i.invoice_no, i.invoice_date, i.basic_paise + i.freight_paise AS"
            " taxable, i.gst_paise, i.status, i.payment_request_id, i.vendor_org_id,"
            " i.project_id, (SELECT max(l.gst_bp) FROM purchase_invoice_lines l"
            " WHERE l.invoice_id = i.id) AS rate_bp, (SELECT l.description FROM"
            " purchase_invoice_lines l WHERE l.invoice_id = i.id ORDER BY l.line_ref LIMIT 1)"
            " AS item FROM purchase_invoices i WHERE i.status <> 'returned'"
        )
    ).all()
    return [
        GstInvoice(
            MODULE,
            SUBJECT,
            r.id,
            r.invoice_no,
            "invoice",
            r.vendor_org_id,
            r.invoice_date,
            int(r.taxable),
            r.gst_paise,
            int(r.rate_bp or 0),
            None,
            f"Purchase invoice - {r.item}"[:300],
            r.project_id,
            r.status == "paid",
            r.payment_request_id if r.status == "verified" else None,
        )
        for r in rows
    ]


register_bill_source(MODULE, _pending_bills)
register_gst_invoice_source(MODULE, _gst_invoices)
register_accrual_source(MODULE, accrual)
