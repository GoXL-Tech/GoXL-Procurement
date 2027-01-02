"""RA bill finance (part 2): invoice -> finance review -> payment approval -> pay & UTR, and
retention release; the order then closes.

Prototype: "Raise tax invoice" (vendor in the portal, or the company on its behalf) ->
"Finance review" with verification checks (taxable value matches the certified bill, GST at
the order's rate, seller GSTIN on file, no billing above the order value) and "Return to
vendor" -> approvals -> "Pay & UTR" (Accounts); "Release retention" once the order is
completed and every bill is paid; the order then closes.
Documents: BR-502 (a failed check holds the bill unless overridden with a comment), BR-506
(payment approvers sign by amount band, then Accounts releases and records the UTR),
ADR-0008 (the payment is recorded, never sent).

The verified bill is posted to the Party Ledger (gross owed, TDS deducted); the payment and
the retention release are recorded there too.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.principal import Principal
from app.modules.payables.public import (
    GstInvoice,
    PendingBill,
    hold_reason,
    pay_bill,
    post_bill,
    register_bill_source,
    register_gst_invoice_source,
    register_retention_source,
    reverse_bill,
)
from app.modules.service_orders.service import (
    MODULE,
    InvalidOrder,
    _audit,
    _bill,
    _order,
    bill_view,
    order_view,
)
from app.modules.vendors.public import party_refs
from app.platform.workflow import public as workflow

TOLERANCE_PAISE = 100  # Rs 1, as in the prototype's checks


# -- invoice ---------------------------------------------------------------------------------


def raise_invoice(
    db: Session,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    bill_id: uuid.UUID,
    *,
    by_vendor: bool,
    invoice_no: str,
    invoice_date: date,
    taxable_paise: int,
    gst_paise: int,
) -> dict[str, Any]:
    """The vendor's tax invoice for a bill the Project Manager approved."""
    bill = _bill(db, bill_id, lock=True)
    if bill.status != "approved":
        raise Conflict(
            f"an invoice can be raised only for an approved bill (this one is {bill.status})"
        )
    number = (invoice_no or "").strip()
    if not number:
        raise InvalidOrder("give the invoice number")
    if invoice_date > date.today():
        raise InvalidOrder("the invoice date cannot be in the future")
    if taxable_paise <= 0 or gst_paise < 0:
        raise InvalidOrder("give the taxable value and the GST")
    clash = db.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM ra_bills WHERE order_id = :o AND id <> :b"
            " AND upper(invoice_no) = upper(:n))"
        ),
        {"o": bill.order_id, "b": bill_id, "n": number},
    )
    if clash:
        raise Conflict("this invoice number is already used on this order")
    db.execute(
        text(
            "UPDATE ra_bills SET status = 'invoiced', invoice_no = :n, invoice_date = :d,"
            " invoice_taxable_paise = :t, invoice_gst_paise = :g, invoiced_by = :u,"
            " invoiced_by_vendor = :v, invoiced_at = now(), returned_reason = NULL,"
            " updated_at = now() WHERE id = :id"
        ),
        {
            "n": number[:40],
            "d": invoice_date,
            "t": taxable_paise,
            "g": gst_paise,
            "u": user_id,
            "v": by_vendor,
            "id": bill_id,
        },
    )
    _audit(
        db,
        org_id,
        user_id,
        "invoice_raised",
        "ra_bill",
        bill_id,
        invoice_no=number,
        by_vendor=by_vendor,
    )
    return bill_view(db, bill_id)


def checks(db: Session, bill_id: uuid.UUID) -> list[dict[str, Any]]:
    """The finance review's verification checks (prototype)."""
    bill = _bill(db, bill_id)
    order = _order(db, bill.order_id)
    if bill.invoice_no is None:
        raise Conflict("no invoice has been raised for this bill")
    expected_gst = bill.invoice_taxable_paise * order.gst_bp // 10000
    ref = party_refs(db, order.org_id, [order.vendor_org_id]).get(order.vendor_org_id)
    billed = int(
        db.scalar(
            text(
                "SELECT coalesce(sum(taxable_paise), 0) FROM ra_bills WHERE order_id = :o"
                " AND status <> 'rejected'"
            ),
            {"o": order.id},
        )
        or 0
    )
    return [
        {
            "check": "Invoice taxable value matches the certified bill",
            "ok": abs(bill.invoice_taxable_paise - bill.taxable_paise) <= TOLERANCE_PAISE,
        },
        {
            "check": f"GST worked out at the order's rate ({order.gst_bp / 100:g}%)",
            "ok": abs(bill.invoice_gst_paise - expected_gst) <= TOLERANCE_PAISE,
        },
        {"check": "Seller GSTIN on file", "ok": bool(ref and ref.gstin)},
        {
            "check": "Within the order value (no billing above it)",
            "ok": billed <= order.value_paise,
        },
    ]


def verify(db: Session, actor: Principal, bill_id: uuid.UUID, note: str | None) -> dict[str, Any]:
    """Accounts verifies the invoice against the certified bill. A failed check holds the
    bill unless overridden with a comment (BR-502). The bill is posted to the Party Ledger and
    sent to the payment approval ladder for its net amount (BR-506)."""
    bill = _bill(db, bill_id, lock=True)
    if bill.status != "invoiced":
        raise Conflict(f"only an invoiced bill can be verified (this one is {bill.status})")
    _not_on_gst_hold(db, bill_id)
    failed = [c["check"] for c in checks(db, bill_id) if not c["ok"]]
    comment = (note or "").strip()
    if failed and not comment:
        raise InvalidOrder(
            "these checks failed: "
            + "; ".join(failed)
            + ". Return the invoice to the vendor, or give a comment to override (BR-502)."
        )
    order = _order(db, bill.order_id)
    entries = post_bill(
        db,
        actor,
        vendor_org_id=order.vendor_org_id,
        entry_date=bill.invoice_date,
        gross_paise=bill.taxable_paise + bill.gst_paise,
        tds_paise=bill.tds_paise,
        reference=bill.invoice_no,
        particulars=f"RA bill {bill.bill_no} on {order.order_no} - {order.title}"[:300],
        project_id=order.project_id,
        source=("ra_bill", bill_id),
    )
    req = workflow.start(
        db,
        actor,
        ladder="payment",
        owner_module=MODULE,
        subject_type="ra_bill",
        subject_id=str(bill_id),
        amount_paise=bill.net_paise,
        project_id=order.project_id,
        title=f"{bill.bill_no} ({order.order_no}) - invoice {bill.invoice_no}",
    )
    status = "cleared" if req["status"] == "approved" else "in_finance"
    db.execute(
        text(
            "UPDATE ra_bills SET status = :s, verified_by = :u, verified_at = now(),"
            " verify_note = :n, checks_failed = :f, ledger_entry_ids = :e,"
            " finance_request_id = :r, updated_at = now() WHERE id = :id"
        ),
        {
            "s": status,
            "u": actor.user_id,
            "n": comment[:1000] or None,
            "f": failed,
            "e": entries,
            "r": req["id"],
            "id": bill_id,
        },
    )
    _audit(
        db, actor.org_id, actor.user_id, "invoice_verified", "ra_bill", bill_id, overridden=failed
    )
    return bill_view(db, bill_id)


def _undo_finance(db: Session, actor: Principal, bill: Any, reason: str) -> None:
    if bill.ledger_entry_ids:
        reverse_bill(db, actor, list(bill.ledger_entry_ids), reason)
    db.execute(
        text(
            "UPDATE ra_bills SET status = 'approved', invoice_no = NULL, invoice_date = NULL,"
            " invoice_taxable_paise = NULL, invoice_gst_paise = NULL, invoiced_by = NULL,"
            " invoiced_by_vendor = NULL, invoiced_at = NULL, verified_by = NULL,"
            " verified_at = NULL, verify_note = NULL, checks_failed = NULL,"
            " ledger_entry_ids = NULL, finance_request_id = NULL, returned_reason = :r,"
            " updated_at = now() WHERE id = :id"
        ),
        {"r": reason[:1000], "id": bill.id},
    )


def sync_finance(db: Session, actor: Principal, bill_id: uuid.UUID) -> str:
    """A bill in finance follows its payment approval: approved -> cleared; rejected or
    withdrawn -> back to the vendor (its ledger lines are reversed)."""
    bill = _bill(db, bill_id, lock=True)
    if bill.status != "in_finance":
        return str(bill.status)
    req = workflow.for_subject(
        db, owner_module=MODULE, subject_type="ra_bill", subject_id=str(bill_id)
    )
    if req is None:
        return str(bill.status)
    if req["status"] == "approved":
        db.execute(
            text("UPDATE ra_bills SET status = 'cleared', updated_at = now() WHERE id = :id"),
            {"id": bill_id},
        )
        return "cleared"
    if req["status"] in ("rejected", "withdrawn"):
        _undo_finance(db, actor, bill, f"Payment approval {req['status']}")
        return "approved"
    return str(bill.status)


def return_to_vendor(
    db: Session, actor: Principal, bill_id: uuid.UUID, reason: str
) -> dict[str, Any]:
    """The invoice goes back to the vendor for correction (prototype "Return to vendor")."""
    if not (reason or "").strip():
        raise InvalidOrder("give the reason")
    bill = _bill(db, bill_id, lock=True)
    if bill.status not in ("invoiced", "in_finance"):
        raise Conflict(f"a {bill.status} bill cannot be returned")
    if bill.status == "in_finance":
        req = workflow.for_subject(
            db, owner_module=MODULE, subject_type="ra_bill", subject_id=str(bill_id)
        )
        if req is not None and req["status"] in ("pending", "clarification"):
            workflow.withdraw(db, actor, req["id"], reason=reason)
    _undo_finance(db, actor, bill, reason.strip())
    _audit(db, actor.org_id, actor.user_id, "invoice_returned", "ra_bill", bill_id, reason=reason)
    return bill_view(db, bill_id)


# -- payment ---------------------------------------------------------------------------------


def _maybe_close(db: Session, org_id: uuid.UUID, user_id: uuid.UUID, order_id: uuid.UUID) -> None:
    """Completed, every bill paid and the retention released (or none held) -> closed."""
    order = _order(db, order_id, lock=True)
    if order.status != "completed":
        return
    open_bills = db.scalar(
        text(
            "SELECT count(*) FROM ra_bills WHERE order_id = :o"
            " AND status NOT IN ('paid', 'rejected')"
        ),
        {"o": order_id},
    )
    if open_bills:
        return
    held = _retention_held(db, order_id)
    if held > 0 and order.retention_payment_id is None:
        return
    db.execute(
        text(
            "UPDATE service_orders SET status = 'closed', closed_at = now(), updated_at = now()"
            " WHERE id = :id"
        ),
        {"id": order_id},
    )
    _audit(db, org_id, user_id, "order_closed", "service_order", order_id)


def pay(
    db: Session,
    actor: Principal,
    bill_id: uuid.UUID,
    *,
    paid_on: date,
    mode: str,
    utr: str | None,
) -> dict[str, Any]:
    """Accounts records the payment of a cleared bill (its net amount)."""
    _not_on_gst_hold(db, bill_id)
    if sync_finance(db, actor, bill_id) != "cleared":
        bill = _bill(db, bill_id)
        raise Conflict(f"only a bill cleared by finance can be paid (this one is {bill.status})")
    bill = _bill(db, bill_id, lock=True)
    order = _order(db, bill.order_id)
    payment = pay_bill(
        db,
        actor,
        vendor_org_id=order.vendor_org_id,
        amount_paise=bill.net_paise,
        kind="against_bills",
        paid_on=paid_on,
        mode=mode,
        utr=utr,
        project_id=order.project_id,
        purpose=f"{bill.bill_no} / invoice {bill.invoice_no} ({order.order_no})",
        source=(MODULE, "ra_bill", bill_id),
        approval_request_id=bill.finance_request_id,
    )
    db.execute(
        text(
            "UPDATE ra_bills SET status = 'paid', payment_id = :p, paid_at = now(),"
            " updated_at = now() WHERE id = :id"
        ),
        {"p": payment["id"], "id": bill_id},
    )
    _audit(
        db,
        actor.org_id,
        actor.user_id,
        "ra_bill_paid",
        "ra_bill",
        bill_id,
        payment_id=payment["id"],
    )
    _maybe_close(db, actor.org_id, actor.user_id, order.id)
    return bill_view(db, bill_id)


# -- retention -------------------------------------------------------------------------------


def _retention_held(db: Session, order_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            text(
                "SELECT coalesce(sum(retention_paise), 0) FROM ra_bills WHERE order_id = :o"
                " AND status <> 'rejected'"
            ),
            {"o": order_id},
        )
        or 0
    )


def request_retention(db: Session, actor: Principal, order_id: uuid.UUID) -> dict[str, Any]:
    """After completion, with every bill paid, the retention release goes for payment
    approval (BR-506)."""
    order = _order(db, order_id, lock=True)
    if order.status != "completed":
        raise Conflict("retention is released only after the order is completed")
    unpaid = db.scalar(
        text(
            "SELECT count(*) FROM ra_bills WHERE order_id = :o"
            " AND status NOT IN ('paid', 'rejected')"
        ),
        {"o": order_id},
    )
    if unpaid:
        raise Conflict("every bill must be paid before the retention is released")
    held = _retention_held(db, order_id)
    if held <= 0:
        raise Conflict("no retention is held on this order")
    if order.retention_request_id is not None:
        raise Conflict("the retention release has already been requested")
    req = workflow.start(
        db,
        actor,
        ladder="payment",
        owner_module=MODULE,
        subject_type="retention",
        subject_id=str(order_id),
        amount_paise=held,
        project_id=order.project_id,
        title=f"Retention release - {order.order_no} {order.title}",
    )
    db.execute(
        text(
            "UPDATE service_orders SET retention_paise = :h, retention_request_id = :r,"
            " updated_at = now() WHERE id = :id"
        ),
        {"h": held, "r": req["id"], "id": order_id},
    )
    _audit(
        db,
        actor.org_id,
        actor.user_id,
        "retention_requested",
        "service_order",
        order_id,
        retention_paise=held,
    )
    return order_view(db, order_id)


def release_retention(
    db: Session,
    actor: Principal,
    order_id: uuid.UUID,
    *,
    paid_on: date,
    mode: str,
    utr: str | None,
) -> dict[str, Any]:
    order = _order(db, order_id, lock=True)
    if order.retention_request_id is None:
        raise Conflict("request the retention release first")
    if order.retention_payment_id is not None:
        raise Conflict("the retention has already been released")
    req = workflow.for_subject(
        db, owner_module=MODULE, subject_type="retention", subject_id=str(order_id)
    )
    if req is None or req["status"] != "approved":
        status = req["status"] if req else "not requested"
        raise Conflict(f"the retention release is not approved yet ({status})")
    payment = pay_bill(
        db,
        actor,
        vendor_org_id=order.vendor_org_id,
        amount_paise=order.retention_paise,
        kind="retention",
        paid_on=paid_on,
        mode=mode,
        utr=utr,
        project_id=order.project_id,
        purpose=f"retention on {order.order_no}",
        source=(MODULE, "retention", order_id),
        approval_request_id=order.retention_request_id,
    )
    db.execute(
        text(
            "UPDATE service_orders SET retention_payment_id = :p, retention_released_at = now(),"
            " updated_at = now() WHERE id = :id"
        ),
        {"p": payment["id"], "id": order_id},
    )
    _audit(
        db,
        actor.org_id,
        actor.user_id,
        "retention_released",
        "service_order",
        order_id,
        payment_id=payment["id"],
    )
    _maybe_close(db, actor.org_id, actor.user_id, order_id)
    return order_view(db, order_id)


def after_completion(db: Session, actor: Principal, order_id: uuid.UUID) -> None:
    """Called when an order is marked completed: it may already be fully settled."""
    _maybe_close(db, actor.org_id, actor.user_id, order_id)


# -- unpaid RA bills for the Bills & Payables screen -----------------------------------------


def _pending_bills(db: Session) -> list[PendingBill]:
    """Every RA bill not yet paid (and not rejected): due on its date + the order's payment
    days (prototype), for its net payable."""
    rows = db.execute(
        text(
            "SELECT b.order_id, b.bill_no, b.bill_date, b.status, b.net_paise, o.vendor_org_id,"
            " o.project_id, o.title, o.order_no, o.pay_days, (SELECT l.sac_code FROM"
            " service_order_lines l WHERE l.order_id = o.id ORDER BY l.line_no LIMIT 1) AS sac"
            " FROM ra_bills b JOIN service_orders o ON o.id = b.order_id"
            " WHERE b.status NOT IN ('paid', 'rejected')"
        )
    ).all()
    return [
        PendingBill(
            ref=r.bill_no,
            kind="service",
            vendor_org_id=r.vendor_org_id,
            project_id=r.project_id,
            description=f"RA bill - {r.title}",
            hsn_sac=r.sac,
            amount_paise=r.net_paise,
            invoice_date=r.bill_date,
            due_date=r.bill_date + timedelta(days=r.pay_days),
            status=r.status,
            order_ref=r.order_no,
            record_id=r.order_id,
        )
        for r in rows
    ]


register_bill_source(MODULE, _pending_bills)


def _not_on_gst_hold(db: Session, bill_id: uuid.UUID) -> None:
    """BR-504: payment approval (and payment) is blocked while the invoice is on GST hold."""
    reason = hold_reason(db, MODULE, "ra_bill", bill_id)
    if reason:
        raise Conflict(f"payment is on GST hold: {reason}")


def _gst_invoices(db: Session) -> list[GstInvoice]:
    """RA bills with a vendor tax invoice, for GST Verification."""
    rows = db.execute(
        text(
            "SELECT b.id, b.invoice_no, b.invoice_date, b.invoice_taxable_paise,"
            " b.invoice_gst_paise, b.status, b.finance_request_id, o.vendor_org_id,"
            " o.project_id, o.title, o.gst_bp, (SELECT l.sac_code FROM service_order_lines l"
            " WHERE l.order_id = o.id ORDER BY l.line_no LIMIT 1) AS sac"
            " FROM ra_bills b JOIN service_orders o ON o.id = b.order_id"
            " WHERE b.invoice_no IS NOT NULL"
        )
    ).all()
    return [
        GstInvoice(
            MODULE,
            "ra_bill",
            r.id,
            r.invoice_no,
            "service",
            r.vendor_org_id,
            r.invoice_date,
            r.invoice_taxable_paise,
            r.invoice_gst_paise,
            r.gst_bp,
            r.sac,
            f"RA bill - {r.title}",
            r.project_id,
            r.status == "paid",
            r.finance_request_id if r.status == "in_finance" else None,
        )
        for r in rows
    ]


register_gst_invoice_source(MODULE, _gst_invoices)
_ = NotAvailable


def _retention_by_vendor(db: Session, project_id: uuid.UUID | None = None) -> dict[uuid.UUID, int]:
    """Retention deducted on RA bills that are in the Party Ledger (verified by finance),
    on orders whose retention is not yet released, per contractor."""
    rows = db.execute(
        text(
            "SELECT o.vendor_org_id, sum(b.retention_paise) AS held FROM ra_bills b"
            " JOIN service_orders o ON o.id = b.order_id WHERE b.ledger_entry_ids IS NOT NULL"
            " AND o.retention_released_at IS NULL"
            " AND (CAST(:p AS uuid) IS NULL OR o.project_id = :p) GROUP BY o.vendor_org_id"
        ),
        {"p": project_id},
    ).all()
    return {r.vendor_org_id: int(r.held) for r in rows if r.held}


register_retention_source(MODULE, _retention_by_vendor)
