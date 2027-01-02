"""Purchase invoices and the three-way match (Aarya's half of "POs, Delivery & Invoices",
tab "Invoices & 3-way match").

The flow, as the prototype runs it:

1. **Submit.** The vendor submits its tax invoice against a purchase order from the Vendor
   Portal; Accounts may record it on the vendor's behalf. Allowed once goods have been
   received on the order and while some ordered quantity is not yet invoiced. Per PO line:
   quantity and rate; plus the freight charged. Basic + freight, GST at the order's rates.
   The same invoice number twice from one vendor is refused (BR-503).
2. **Run verification** (Accounts): the three-way match, PO vs GRN vs invoice (BR-501):
   invoiced quantity (with this vendor's earlier verified invoices on the line) within the
   GRN-accepted quantity and within the PO quantity; rate within the company's tolerance of
   the PO rate; freight not above the PO's freight pro-rata by more than max(Rs 500, 5 %).
   Another invoice of this vendor with the same date and amount is flagged as a possible
   duplicate (BR-503). All pass -> **verified**; otherwise -> **mismatch**.
3. **Mismatch** holds the invoice (BR-502) until it is corrected (verification is run again,
   for example after more goods are received) or **overridden with a mandatory comment**,
   or it is **returned to the vendor** with a reason.
4. **Verified**: posted to the Party Ledger and sent to the **payment approval ladder** by
   amount (BR-506). GST hold blocks it (BR-504). Approved -> **approved**; rejected -> the
   invoice is returned to the vendor and its ledger lines reversed.
5. **Pay & UTR**: Accounts records the payment (total incl. GST) with mode and UTR
   (BR-507: recorded, never sent) -> **paid**.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, Forbidden, NotAvailable
from app.core.events import publish
from app.core.principal import OrgKind, Principal
from app.modules.payables.public import (
    Accrual,
    hold_reason,
    pay_bill,
    post_bill,
    reverse_bill,
)
from app.modules.purchase_orders.public import listing as po_listing
from app.modules.purchase_orders.public import po_lines
from app.modules.receiving.public import received_by_order
from app.modules.vendors.public import party_refs
from app.platform.audit.public import record
from app.platform.documents.public import InvalidDocument, download_link, store
from app.platform.documents.public import get as document
from app.platform.organisations.public import match_tolerance_bp
from app.platform.projects.public import get as get_project
from app.platform.projects.public import visible
from app.platform.workflow import public as workflow

MODULE = "invoices"
CAPABILITY = "invoices.core"
VIEW, VERIFY = "invoices.view", "invoices.verify"
PAY = "payables.pay"
SUBJECT = "purchase_invoice"
IST = ZoneInfo("Asia/Kolkata")
PO_VIEW_ALL = "purchase_orders.view_all"
PROJECTS_VIEW_ALL = "projects.view_all"
QTY = Decimal("0.001")
TO_ACTION = ("submitted", "mismatch", "verified", "approved")
COUNTED = ("verified", "approved", "paid")  # earlier invoices the match counts
FREIGHT_SLACK_PAISE = 50_000  # Rs 500, as in the prototype
FREIGHT_SLACK_BP = 500  # 5 %


class InvalidInvoice(ValueError):
    """The invoice cannot be recorded or acted on as entered (422)."""


def today() -> date:
    return datetime.now(IST).date()


def _require(actor: Principal, *perms: str) -> None:
    if actor.org_kind is not OrgKind.BUYER:
        raise NotAvailable()
    if not any(p in actor.permissions for p in perms):
        raise Forbidden("you do not have the right for this")


def require_verify(actor: Principal) -> None:
    _require(actor, VERIFY)


def company_reader(org_id: uuid.UUID) -> Principal:
    """The company itself reading one order for its vendor (no person, every project)."""
    return Principal(
        user_id=uuid.UUID(int=0),
        org_id=org_id,
        org_kind=OrgKind.BUYER,
        permissions=frozenset({VIEW, PROJECTS_VIEW_ALL}),
    )


# What the vendor is shown of its own invoice: nothing about the company's checks.
VENDOR_FIELDS = (
    "id",
    "invoice_no",
    "invoice_date",
    "po_id",
    "po_number",
    "basic_paise",
    "freight_paise",
    "gst_paise",
    "total_paise",
    "due_date",
    "status",
    "submitted_at",
    "lines",
)


def _audit(
    db: Session, org_id: uuid.UUID, user_id: uuid.UUID, action: str, inv_id: Any, **data: Any
) -> None:
    record(
        db,
        org_id=org_id,
        action=f"invoices.{action}",
        actor_user_id=user_id,
        subject_type=SUBJECT,
        subject_id=str(inv_id),
        data={
            "ref": db.scalar(
                text("SELECT invoice_no FROM purchase_invoices WHERE id = :i"), {"i": inv_id}
            ),
            **{k: (str(v) if isinstance(v, uuid.UUID | Decimal) else v) for k, v in data.items()},
        },
    )


def _event(db: Session, org_id: uuid.UUID, event_type: str, inv: Any, **extra: Any) -> None:
    publish(
        db,
        org_id=org_id,
        module=MODULE,
        event_type=f"invoices.{event_type}",
        version=1,
        payload={
            "invoice_id": str(inv.id),
            "invoice_no": inv.invoice_no,
            "po_id": str(inv.po_id),
            "po_number": inv.po_number,
            "vendor_org_id": str(inv.vendor_org_id),
            "project_id": str(inv.project_id),
            "invoice_date": inv.invoice_date.isoformat(),
            "total_paise": inv.total_paise,
            **extra,
        },
    )


def _qty(value: Any, what: str) -> Decimal:
    try:
        q = Decimal(str(value)).quantize(QTY)
    except (InvalidOperation, ValueError) as exc:
        raise InvalidInvoice(f"{what} is not a number") from exc
    return q


def _round(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _gst(amount: int, bp: int) -> int:
    return _round(Decimal(amount) * bp / 10000)


# -- the purchase order, read as the company -------------------------------------------------


def _company(org_id: uuid.UUID) -> Principal:
    """The company itself reading its own orders: no person, every project."""
    return Principal(
        user_id=uuid.UUID(int=0),
        org_id=org_id,
        org_kind=OrgKind.BUYER,
        permissions=frozenset({PO_VIEW_ALL}),
    )


def _order(db: Session, org_id: uuid.UUID, po_id: uuid.UUID) -> dict[str, Any]:
    orders = po_listing(db, _company(org_id), tab="all")
    order = next((o for o in orders if o["id"] == str(po_id)), None)
    if order is None:
        raise NotAvailable()
    return order


def _po_lines(db: Session, po_id: uuid.UUID) -> dict[int, dict[str, Any]]:
    return {int(x["line_ref"]): x for x in po_lines(db, po_id)}


def _accepted(db: Session, po_id: uuid.UUID) -> dict[int, Decimal]:
    out: dict[int, Decimal] = {}
    for key, qty in received_by_order(db, [str(po_id)]).items():
        out[int(key.rsplit(":", 1)[1])] = Decimal(qty)
    return out


def _invoiced(
    db: Session, po_id: uuid.UUID, statuses: tuple[str, ...], exclude: uuid.UUID | None = None
) -> dict[int, Decimal]:
    rows = db.execute(
        text(
            "SELECT l.line_ref, sum(l.qty) AS q FROM purchase_invoice_lines l"
            " JOIN purchase_invoices i ON i.id = l.invoice_id"
            " WHERE i.po_id = :p AND i.status = ANY(:s)"
            " AND (CAST(:x AS uuid) IS NULL OR i.id <> CAST(:x AS uuid))"
            " GROUP BY l.line_ref"
        ),
        {"p": po_id, "s": list(statuses), "x": exclude},
    ).all()
    return {r.line_ref: Decimal(r.q) for r in rows}


# -- submit ----------------------------------------------------------------------------------


def submit(
    db: Session,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    po_id: uuid.UUID,
    *,
    by_vendor: bool,
    invoice_no: str,
    invoice_date: date,
    lines: list[dict[str, Any]],
    freight_paise: int = 0,
) -> dict[str, Any]:
    """The vendor's tax invoice against one purchase order (runs in the company's records;
    the vendor portal switches into them for its own orders only)."""
    order = _order(db, org_id, po_id)
    if order["status"] == "cancelled":
        raise Conflict("this purchase order was cancelled; it cannot be invoiced")
    number = (invoice_no or "").strip()
    if not number:
        raise InvalidInvoice("give the invoice number")
    if len(number) > 40:
        raise InvalidInvoice("the invoice number is longer than 40 characters")
    if invoice_date > today():
        raise InvalidInvoice("the invoice date cannot be in the future")
    if freight_paise < 0:
        raise InvalidInvoice("freight cannot be negative")
    if not lines:
        raise InvalidInvoice("give at least one line: the PO line, quantity and rate")
    po = _po_lines(db, po_id)
    accepted = _accepted(db, po_id)
    if not any(q > 0 for q in accepted.values()):
        raise Conflict("no goods have been received against this order yet (record a GRN first)")
    open_qty = _invoiced(db, po_id, (*TO_ACTION, "paid"))
    if all(open_qty.get(ref, Decimal(0)) >= Decimal(x["quantity"]) for ref, x in po.items()):
        raise Conflict("this purchase order is already fully invoiced")
    seen: set[int] = set()
    rows: list[dict[str, Any]] = []
    for raw in lines:
        ref = int(raw.get("line_ref") or 0)
        if ref not in po:
            raise InvalidInvoice(f"line {ref} is not on {order['number']}")
        if ref in seen:
            raise InvalidInvoice(f"line {ref} is given twice")
        seen.add(ref)
        qty = _qty(raw.get("qty"), f"the quantity on line {ref}")
        rate = int(raw.get("rate_paise") or 0)
        if qty <= 0:
            raise InvalidInvoice(f"give the quantity on line {ref}")
        if rate <= 0:
            raise InvalidInvoice(f"give the rate on line {ref}")
        line = po[ref]
        basic = _round(qty * rate)
        gst_bp = int(line["gst_bp"])
        rows.append(
            {
                "ref": ref,
                "desc": str(line["description"])[:300],
                "uom": line.get("uom"),
                "qty": qty,
                "rate": rate,
                "gst_bp": gst_bp,
                "basic": basic,
                "gst": _gst(basic, gst_bp),
            }
        )
    basic_total = sum(int(r["basic"]) for r in rows)
    gst_total = sum(int(r["gst"]) for r in rows) + _gst(freight_paise, int(order["gst_bp"]))
    total = basic_total + freight_paise + gst_total
    vendor_id = uuid.UUID(order["vendor_org_id"])
    clash = db.scalar(
        text(
            "SELECT invoice_no FROM purchase_invoices WHERE vendor_org_id = :v"
            " AND upper(btrim(invoice_no)) = upper(:n) AND status <> 'returned'"
        ),
        {"v": vendor_id, "n": number},
    )
    if clash:
        raise Conflict(f"invoice {clash} from this vendor is already recorded (BR-503)")
    inv_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO purchase_invoices (id, org_id, po_id, po_number, vendor_org_id,"
            " project_id, invoice_no, invoice_date, basic_paise, freight_paise, gst_paise,"
            " total_paise, due_date, by_vendor, submitted_by) VALUES (:id, :o, :p, :pn, :v,"
            " :pr, :n, :d, :b, :f, :g, :t, :due, :bv, :u)"
        ),
        {
            "id": inv_id,
            "o": org_id,
            "p": po_id,
            "pn": order["number"],
            "v": vendor_id,
            "pr": uuid.UUID(order["project_id"]),
            "n": number,
            "d": invoice_date,
            "b": basic_total,
            "f": freight_paise,
            "g": gst_total,
            "t": total,
            "due": invoice_date + timedelta(days=int(order["credit_days"] or 0)),
            "bv": by_vendor,
            "u": user_id,
        },
    )
    for r in rows:
        db.execute(
            text(
                "INSERT INTO purchase_invoice_lines (invoice_id, org_id, line_ref, description,"
                " uom, qty, rate_paise, gst_bp, basic_paise, gst_paise) VALUES (:i, :o, :l,"
                " :d, :u, :q, :r, :g, :b, :gs)"
            ),
            {
                "i": inv_id,
                "o": org_id,
                "l": r["ref"],
                "d": r["desc"],
                "u": r["uom"],
                "q": r["qty"],
                "r": r["rate"],
                "g": r["gst_bp"],
                "b": r["basic"],
                "gs": r["gst"],
            },
        )
    inv = _row(db, inv_id)
    _audit(db, org_id, user_id, "invoice_submitted", inv_id, invoice_no=number, by_vendor=by_vendor)
    _event(db, org_id, "invoice_submitted", inv, by_vendor=by_vendor)
    return view(db, inv_id)


def attach(
    db: Session, actor: Principal, inv_id: uuid.UUID, filename: str, data: bytes
) -> dict[str, Any]:
    """The invoice's PDF or photo (one file; a new one replaces the link)."""
    inv = _row(db, inv_id)
    if inv.status in ("paid", "returned"):
        raise Conflict(f"a {inv.status} invoice cannot be changed")
    try:
        doc = store(
            db,
            org_id=actor.org_id,
            owner_module=MODULE,
            purpose="vendor_invoice",
            filename=filename,
            data=data,
            subject=(SUBJECT, str(inv_id)),
            uploaded_by=actor.user_id,
        )
    except InvalidDocument as exc:
        raise InvalidInvoice(str(exc)) from exc
    db.execute(
        text("UPDATE purchase_invoices SET document_id = :d, updated_at = now() WHERE id = :id"),
        {"d": doc.id, "id": inv_id},
    )
    return view(db, inv_id)


# -- the three-way match ----------------------------------------------------------------------


def match(db: Session, inv_id: uuid.UUID) -> dict[str, Any]:
    """BR-501: PO vs GRN vs invoice, line by line, as it stands now."""
    inv = _row(db, inv_id)
    order = _order(db, inv.org_id, inv.po_id)
    po = _po_lines(db, inv.po_id)
    accepted = _accepted(db, inv.po_id)
    before = _invoiced(db, inv.po_id, COUNTED, exclude=inv.id)
    tol = match_tolerance_bp(db, inv.org_id)
    issues: list[str] = []
    out_lines = []
    at_po_rate = Decimal(0)
    for line in _lines(db, inv_id):
        ref = line["line_ref"]
        p = po.get(ref)
        qty = Decimal(line["qty"])
        got = accepted.get(ref, Decimal(0))
        prev = before.get(ref, Decimal(0))
        po_qty = Decimal(p["quantity"]) if p else Decimal(0)
        po_rate = int(p["basic_rate_paise"]) if p else 0
        at_po_rate += qty * po_rate
        variance_bp = (
            Decimal(line["rate_paise"] - po_rate) * 10000 / po_rate if po_rate else Decimal(0)
        )
        within_grn = qty + prev <= got
        within_po = qty + prev <= po_qty
        rate_ok = abs(variance_bp) <= tol
        label = f"Line {ref}"
        if not within_grn:
            issues.append(
                f"{label}: invoiced qty {_fmt(qty + prev)} exceeds GRN-accepted qty {_fmt(got)}"
            )
        if not within_po:
            issues.append(f"{label}: invoiced qty {_fmt(qty + prev)} exceeds PO qty {_fmt(po_qty)}")
        if not rate_ok:
            issues.append(
                f"{label}: rate {_rupees(line['rate_paise'])} differs from PO rate"
                f" {_rupees(po_rate)} by {_pct(variance_bp)} (tolerance ±{_pct(Decimal(tol))})"
            )
        out_lines.append(
            {
                "line_ref": ref,
                "description": line["description"],
                "uom": line["uom"],
                "po_qty": str(po_qty),
                "po_rate_paise": po_rate,
                "grn_accepted_qty": str(got),
                "invoiced_before_qty": str(prev),
                "qty": str(qty),
                "rate_paise": line["rate_paise"],
                "rate_variance_bp": str(variance_bp.quantize(Decimal("0.01"))),
                "checks": {
                    "qty_within_grn": within_grn,
                    "qty_within_po": within_po,
                    "rate_within_tolerance": rate_ok,
                },
            }
        )
    basic_value = int(order["basic_value_paise"] or 0)
    pro_rata = (
        _round(Decimal(order["freight_paise"] or 0) * at_po_rate / basic_value)
        if basic_value
        else 0
    )
    slack = max(FREIGHT_SLACK_PAISE, pro_rata * FREIGHT_SLACK_BP // 10000)
    freight_ok = inv.freight_paise - pro_rata <= slack
    if not freight_ok:
        issues.append(f"Freight {_rupees(inv.freight_paise)} above PO pro-rata {_rupees(pro_rata)}")
    twin = db.scalar(
        text(
            "SELECT invoice_no FROM purchase_invoices WHERE vendor_org_id = :v AND id <> :i"
            " AND invoice_date = :d AND total_paise = :t AND status <> 'returned' LIMIT 1"
        ),
        {"v": inv.vendor_org_id, "i": inv.id, "d": inv.invoice_date, "t": inv.total_paise},
    )
    if twin:
        issues.append(f"Possible duplicate of invoice {twin} (same date and amount)")
    return {
        "pass": not issues,
        "issues": issues,
        "tolerance_bp": tol,
        "lines": out_lines,
        "freight": {
            "invoiced_paise": inv.freight_paise,
            "po_freight_paise": int(order["freight_paise"] or 0),
            "pro_rata_paise": pro_rata,
            "ok": freight_ok,
        },
        "possible_duplicate_of": twin,
    }


def _fmt(q: Decimal) -> str:
    return f"{q.normalize():f}"


def _rupees(paise: int) -> str:
    return f"Rs {Decimal(paise) / 100:,.2f}"


def _pct(bp: Decimal) -> str:
    return f"{(bp / 100).quantize(Decimal('0.01'))}%"


def run_verification(db: Session, actor: Principal, inv_id: uuid.UUID) -> dict[str, Any]:
    """Accounts runs the three-way match: verified (and on to payment approval) or mismatch
    (held, BR-502)."""
    _require(actor, VERIFY)
    inv = _row(db, inv_id, lock=True)
    if inv.status not in ("submitted", "mismatch"):
        raise Conflict(
            f"only a submitted or mismatched invoice is verified (this one is {inv.status})"
        )
    result = match(db, inv_id)
    db.execute(
        text(
            "UPDATE purchase_invoices SET match_issues = CAST(:m AS text[]), checked_by = :u,"
            " checked_at = now(), updated_at = now() WHERE id = :id"
        ),
        {"m": result["issues"], "u": actor.user_id, "id": inv_id},
    )
    if result["pass"]:
        return _verify(db, actor, inv_id, note=None)
    db.execute(
        text("UPDATE purchase_invoices SET status = 'mismatch', updated_at = now() WHERE id = :id"),
        {"id": inv_id},
    )
    _audit(db, actor.org_id, actor.user_id, "mismatch_found", inv_id, issues=result["issues"])
    if inv.status != "mismatch":
        _event(db, actor.org_id, "mismatch_found", inv, issues=result["issues"])
    return view(db, inv_id)


def override(db: Session, actor: Principal, inv_id: uuid.UUID, note: str) -> dict[str, Any]:
    """BR-502: a mismatch is overridden only with a comment, kept in the audit trail."""
    _require(actor, VERIFY)
    comment = (note or "").strip()
    if not comment:
        raise InvalidInvoice("give the reason for overriding the mismatch")
    inv = _row(db, inv_id, lock=True)
    if inv.status != "mismatch":
        raise Conflict(f"only a mismatched invoice can be overridden (this one is {inv.status})")
    return _verify(db, actor, inv_id, note=comment)


def _not_on_gst_hold(db: Session, inv_id: uuid.UUID) -> None:
    """BR-504: payment approval (and payment) is blocked while the invoice is on GST hold."""
    reason = hold_reason(db, MODULE, SUBJECT, inv_id)
    if reason:
        raise Conflict(f"payment is on GST hold: {reason}")


def _verify(
    db: Session, actor: Principal, inv_id: uuid.UUID, *, note: str | None
) -> dict[str, Any]:
    _not_on_gst_hold(db, inv_id)
    inv = _row(db, inv_id)
    entries = post_bill(
        db,
        actor,
        vendor_org_id=inv.vendor_org_id,
        entry_date=inv.invoice_date,
        gross_paise=inv.total_paise,
        tds_paise=0,
        reference=inv.invoice_no,
        particulars=f"Purchase invoice {inv.invoice_no} on {inv.po_number}"[:300],
        project_id=inv.project_id,
        source=(SUBJECT, inv_id),
    )
    req = workflow.start(
        db,
        actor,
        ladder="payment",
        owner_module=MODULE,
        subject_type=SUBJECT,
        subject_id=str(inv_id),
        amount_paise=inv.total_paise,
        project_id=inv.project_id,
        title=f"Invoice {inv.invoice_no} ({inv.po_number})",
    )
    approved = req["status"] == "approved"
    db.execute(
        text(
            "UPDATE purchase_invoices SET status = :s, override_note = :n, verified_by = :u,"
            " verified_at = now(), ledger_entry_ids = :e, payment_request_id = :r,"
            " approved_at = CASE WHEN :a THEN now() END, updated_at = now() WHERE id = :id"
        ),
        {
            "s": "approved" if approved else "verified",
            "n": note[:1000] if note else None,
            "u": actor.user_id,
            "e": entries,
            "r": req["id"],
            "a": approved,
            "id": inv_id,
        },
    )
    _audit(
        db,
        actor.org_id,
        actor.user_id,
        "mismatch_overridden" if note else "invoice_verified",
        inv_id,
        note=note,
    )
    _event(db, actor.org_id, "invoice_verified", inv, overridden=bool(note))
    return view(db, inv_id)


# -- return to vendor and the payment approval's decision -------------------------------------


def _undo(db: Session, actor: Principal, inv: Any, reason: str) -> None:
    if inv.ledger_entry_ids:
        reverse_bill(db, actor, list(inv.ledger_entry_ids), reason)
    db.execute(
        text(
            "UPDATE purchase_invoices SET status = 'returned', returned_reason = :r,"
            " returned_at = now(), updated_at = now() WHERE id = :id"
        ),
        {"r": reason[:1000], "id": inv.id},
    )


def return_to_vendor(
    db: Session, actor: Principal, inv_id: uuid.UUID, reason: str
) -> dict[str, Any]:
    """The invoice goes back to the vendor for correction; its number is free again."""
    _require(actor, VERIFY)
    why = (reason or "").strip()
    if not why:
        raise InvalidInvoice("give the reason")
    inv = _row(db, inv_id, lock=True)
    if inv.status not in ("submitted", "mismatch", "verified"):
        raise Conflict(f"a {inv.status} invoice cannot be returned")
    if inv.status == "verified" and inv.payment_request_id is not None:
        req = workflow.for_subject(
            db, owner_module=MODULE, subject_type=SUBJECT, subject_id=str(inv_id)
        )
        if req is not None and req["status"] in ("pending", "clarification"):
            workflow.withdraw(db, actor, req["id"], reason=why)
    _undo(db, actor, inv, why)
    _audit(db, actor.org_id, actor.user_id, "invoice_returned", inv_id, reason=why)
    return view(db, inv_id)


def apply_decision(
    db: Session,
    *,
    org_id: uuid.UUID,
    request_id: uuid.UUID,
    outcome: str,
    decided_by: uuid.UUID | None,
) -> None:
    """The payment approval was decided (relay). Approved -> approved; rejected -> back to
    the vendor with its ledger lines reversed. Anything else changes nothing."""
    inv = db.execute(
        text(
            "SELECT * FROM purchase_invoices WHERE payment_request_id = :r AND status = 'verified'"
            " FOR UPDATE"
        ),
        {"r": request_id},
    ).one_or_none()
    if inv is None:
        return
    user = decided_by or uuid.UUID(int=0)
    if outcome == "approved":
        db.execute(
            text(
                "UPDATE purchase_invoices SET status = 'approved', approved_at = now(),"
                " updated_at = now() WHERE id = :id"
            ),
            {"id": inv.id},
        )
        _audit(db, org_id, user, "payment_approved", inv.id)
    elif outcome in ("rejected", "withdrawn"):
        actor = Principal(
            user_id=user, org_id=org_id, org_kind=OrgKind.BUYER, permissions=frozenset()
        )
        _undo(db, actor, inv, f"Payment approval {outcome}")
        _audit(db, org_id, user, "invoice_returned", inv.id, reason=f"payment approval {outcome}")


def _sync(db: Session, inv_id: uuid.UUID) -> None:
    """Catch up with the payment approval if its decision has not been delivered yet."""
    inv = _row(db, inv_id)
    if inv.status != "verified" or inv.payment_request_id is None:
        return
    req = workflow.for_subject(
        db, owner_module=MODULE, subject_type=SUBJECT, subject_id=str(inv_id)
    )
    if req is not None and req["status"] in ("approved", "rejected", "withdrawn"):
        apply_decision(
            db,
            org_id=inv.org_id,
            request_id=inv.payment_request_id,
            outcome=req["status"],
            decided_by=None,
        )


# -- payment ---------------------------------------------------------------------------------


def pay(
    db: Session,
    actor: Principal,
    inv_id: uuid.UUID,
    *,
    paid_on: date,
    mode: str,
    utr: str | None,
) -> dict[str, Any]:
    """Accounts records the payment of an approved invoice (its total incl. GST)."""
    _require(actor, PAY)
    _not_on_gst_hold(db, inv_id)
    _sync(db, inv_id)
    inv = _row(db, inv_id, lock=True)
    if inv.status != "approved":
        raise Conflict(
            f"only an invoice approved for payment can be paid (this one is {inv.status})"
        )
    payment = pay_bill(
        db,
        actor,
        vendor_org_id=inv.vendor_org_id,
        amount_paise=inv.total_paise,
        kind="against_bills",
        paid_on=paid_on,
        mode=mode,
        utr=utr,
        project_id=inv.project_id,
        purpose=f"Invoice {inv.invoice_no} ({inv.po_number})",
        source=(MODULE, SUBJECT, inv_id),
        approval_request_id=inv.payment_request_id,
    )
    db.execute(
        text(
            "UPDATE purchase_invoices SET status = 'paid', payment_id = :p, paid_at = now(),"
            " updated_at = now() WHERE id = :id"
        ),
        {"p": payment["id"], "id": inv_id},
    )
    _audit(db, actor.org_id, actor.user_id, "invoice_paid", inv_id, payment_id=payment["id"])
    _event(
        db,
        actor.org_id,
        "invoice_paid",
        inv,
        payment_id=str(payment["id"]),
        paid_on=paid_on.isoformat(),
    )
    return view(db, inv_id)


# -- reading ---------------------------------------------------------------------------------


_PLAIN = "SELECT * FROM purchase_invoices WHERE id = :id"
_LOCKED = _PLAIN + " FOR UPDATE"


def _row(db: Session, inv_id: uuid.UUID, *, lock: bool = False) -> Any:
    row = db.execute(
        text(_LOCKED if lock else _PLAIN),
        {"id": inv_id},
    ).one_or_none()
    if row is None:
        raise NotAvailable()
    return row


def _lines(db: Session, inv_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT line_ref, description, uom, qty, rate_paise, gst_bp, basic_paise, gst_paise"
            " FROM purchase_invoice_lines WHERE invoice_id = :i ORDER BY line_ref"
        ),
        {"i": inv_id},
    ).mappings()
    return [{**dict(r), "qty": str(r["qty"])} for r in rows]


def _summary_view(row: Any, vendor: str | None, project: str | None) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "invoice_no": row.invoice_no,
        "invoice_date": row.invoice_date.isoformat(),
        "po_id": str(row.po_id),
        "po_number": row.po_number,
        "vendor_org_id": str(row.vendor_org_id),
        "vendor_name": vendor,
        "project_id": str(row.project_id),
        "project_code": project,
        "basic_paise": row.basic_paise,
        "freight_paise": row.freight_paise,
        "gst_paise": row.gst_paise,
        "total_paise": row.total_paise,
        "due_date": row.due_date.isoformat(),
        "status": row.status,
        "by_vendor": row.by_vendor,
        "submitted_at": row.submitted_at.isoformat(),
        "match_issues": list(row.match_issues) if row.match_issues is not None else None,
        "override_note": row.override_note,
        "returned_reason": row.returned_reason,
        "paid_at": row.paid_at.isoformat() if row.paid_at else None,
    }


def view(db: Session, inv_id: uuid.UUID) -> dict[str, Any]:
    row = _row(db, inv_id)
    ref = party_refs(db, row.org_id, [row.vendor_org_id]).get(row.vendor_org_id)
    project = get_project(db, row.project_id)
    out = _summary_view(row, ref.name if ref else None, project.code if project else None)
    out["lines"] = _lines(db, inv_id)
    out["document_id"] = str(row.document_id) if row.document_id else None
    out["bill_file"] = _file_name(db, row.document_id) if row.document_id else None
    out["payment_request_id"] = str(row.payment_request_id) if row.payment_request_id else None
    out["payment_id"] = str(row.payment_id) if row.payment_id else None
    out["verified_at"] = row.verified_at.isoformat() if row.verified_at else None
    out["approved_at"] = row.approved_at.isoformat() if row.approved_at else None
    return out


def _sees(db: Session, actor: Principal, project_id: uuid.UUID) -> bool:
    """Accounts (verify or pay) works company-wide; everyone else sees the invoices of the
    projects they may see."""
    if VERIFY in actor.permissions or PAY in actor.permissions:
        return True
    return visible(db, actor, project_id)


def _visible_row(db: Session, actor: Principal, inv_id: uuid.UUID) -> Any:
    _require(actor, VIEW, VERIFY)
    row = _row(db, inv_id)
    if not _sees(db, actor, row.project_id):
        raise NotAvailable()
    return row


def _file_name(db: Session, document_id: uuid.UUID) -> str | None:
    try:
        return str(document(db, document_id, owner_module=MODULE).safe_filename)
    except NotAvailable:
        return None


def bill_link(db: Session, actor: Principal, inv_id: uuid.UUID) -> dict[str, str]:
    """A short-lived link to open the invoice's bill file, for a person who may see the
    invoice (the same check as opening it)."""
    row = _visible_row(db, actor, inv_id)
    if row.document_id is None:
        raise NotAvailable()
    url = download_link(db, row.document_id, owner_module=MODULE, principal=actor)
    return {"url": url, "filename": _file_name(db, row.document_id) or "bill"}


def vendor_bill_link(db: Session, actor: Principal, inv_id: uuid.UUID) -> dict[str, str]:
    """Vendor context: a link to the bill file of one of the vendor's own invoices."""
    mine = next((r for r in for_vendor(db) if r["id"] == str(inv_id)), None)
    if mine is None or not mine.get("document_id"):
        raise NotAvailable()
    url = download_link(
        db,
        uuid.UUID(mine["document_id"]),
        owner_module=MODULE,
        principal=actor,
        document_org_id=uuid.UUID(mine["company_org_id"]),
    )
    return {"url": url, "filename": f"bill-{mine['invoice_no']}"}


def get(db: Session, actor: Principal, inv_id: uuid.UUID) -> dict[str, Any]:
    """One invoice with the three-way match (live while it can still change)."""
    row = _visible_row(db, actor, inv_id)
    _sync(db, inv_id)
    out = view(db, inv_id)
    if row.status in ("paid", "returned"):
        out["match"] = None
    else:
        out["match"] = match(db, inv_id)
    return out


def listing(
    db: Session,
    actor: Principal,
    *,
    status: str | None = None,
    po_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    """The Invoices & 3-way match tab, newest first, for the projects this person sees."""
    _require(actor, VIEW, VERIFY)
    where: list[str] = ["true"]
    params: dict[str, Any] = {}
    if status == "to_action":
        where.append("status = ANY(:s)")
        params["s"] = list(TO_ACTION)
    elif status:
        where.append("status = :st")
        params["st"] = status
    if po_id is not None:
        where.append("po_id = :p")
        params["p"] = po_id
    if project_id is not None:
        where.append("project_id = :pr")
        params["pr"] = project_id
    rows = db.execute(
        text(
            "SELECT * FROM purchase_invoices WHERE "  # noqa: S608 - fixed filters
            + " AND ".join(where)
            + " ORDER BY submitted_at DESC"
        ),
        params,
    ).all()
    seen: dict[uuid.UUID, bool] = {}
    out_rows = []
    for r in rows:
        if r.project_id not in seen:
            seen[r.project_id] = _sees(db, actor, r.project_id)
        if seen[r.project_id]:
            out_rows.append(r)
    refs = party_refs(db, actor.org_id, list({r.vendor_org_id for r in out_rows}))
    codes = {}
    for p in {r.project_id for r in out_rows}:
        info = get_project(db, p)
        codes[p] = info.code if info else None
    return [
        _summary_view(
            r,
            refs[r.vendor_org_id].name if r.vendor_org_id in refs else None,
            codes.get(r.project_id),
        )
        for r in out_rows
    ]


def summary(db: Session, actor: Principal, project_id: uuid.UUID | None = None) -> dict[str, Any]:
    """The screen's count box "Invoices to action" (with mismatches) and the rest."""
    rows = listing(db, actor, project_id=project_id)
    counts = {s: 0 for s in ("submitted", "mismatch", "verified", "approved", "paid", "returned")}
    for r in rows:
        counts[r["status"]] += 1
    acting = [r for r in rows if r["status"] in TO_ACTION]
    return {
        "to_action": len(acting),
        "to_action_paise": sum(r["total_paise"] for r in acting),
        "mismatch": counts["mismatch"],
        "by_status": counts,
    }


def for_order(db: Session, actor: Principal, po_id: uuid.UUID) -> dict[str, Any]:
    """What can still be invoiced on one order (for the "Record invoice" form)."""
    _require(actor, VIEW, VERIFY)
    order = _order(db, actor.org_id, po_id)
    if not _sees(db, actor, uuid.UUID(order["project_id"])):
        raise NotAvailable()
    accepted = _accepted(db, po_id)
    invoiced = _invoiced(db, po_id, (*TO_ACTION, "paid"))
    lines = []
    for ref, line in sorted(_po_lines(db, po_id).items()):
        ordered = Decimal(line["quantity"])
        got = accepted.get(ref, Decimal(0))
        done = invoiced.get(ref, Decimal(0))
        lines.append(
            {
                "line_ref": ref,
                "description": line["description"],
                "uom": line["uom"],
                "po_qty": str(ordered),
                "po_rate_paise": int(line["basic_rate_paise"]),
                "gst_bp": int(line["gst_bp"]),
                "grn_accepted_qty": str(got),
                "invoiced_qty": str(done),
                "suggested_qty": str(max(Decimal(0), min(ordered, got) - done)),
            }
        )
    can = any(q > 0 for q in accepted.values()) and any(
        Decimal(x["invoiced_qty"]) < Decimal(x["po_qty"]) for x in lines
    )
    return {
        "po_id": str(po_id),
        "po_number": order["number"],
        "status": order["status"],
        "freight_paise": int(order["freight_paise"] or 0),
        "gst_bp": int(order["gst_bp"]),
        "credit_days": int(order["credit_days"] or 0),
        "can_invoice": can and order["status"] != "cancelled",
        "lines": lines,
    }


# -- for other modules -----------------------------------------------------------------------


def invoiced_by_order(db: Session, po_ids: list[str] | None = None) -> dict[str, str]:
    """Invoiced quantity per purchase order line (any invoice not returned), own company,
    {"<po_id>:<line_ref>": "qty"}."""
    rows = db.execute(
        text(
            "SELECT i.po_id, l.line_ref, sum(l.qty) AS q FROM purchase_invoice_lines l"
            " JOIN purchase_invoices i ON i.id = l.invoice_id WHERE i.status <> 'returned'"
            " AND (CAST(:ids AS uuid[]) IS NULL OR i.po_id = ANY (CAST(:ids AS uuid[])))"
            " GROUP BY i.po_id, l.line_ref"
        ),
        {"ids": po_ids},
    ).all()
    return {f"{r.po_id}:{r.line_ref}": str(r.q) for r in rows}


def billed_by_order(db: Session, po_ids: list[str]) -> dict[str, dict[str, int]]:
    """Invoiced and paid amounts (incl. GST) per purchase order, own company: invoiced is
    any invoice not returned, paid is the paid ones. For Bulk Orders' billing by site."""
    rows = db.execute(
        text(
            "SELECT po_id, sum(total_paise) AS invoiced,"
            " coalesce(sum(total_paise) FILTER (WHERE status = 'paid'), 0) AS paid"
            " FROM purchase_invoices WHERE status <> 'returned'"
            " AND po_id = ANY (CAST(:ids AS uuid[])) GROUP BY po_id"
        ),
        {"ids": po_ids},
    ).all()
    return {
        str(r.po_id): {"invoiced_paise": int(r.invoiced), "paid_paise": int(r.paid)} for r in rows
    }


def invoiced_spend(db: Session) -> list[dict[str, Any]]:
    """Money owed or paid on verified purchase invoices (verified, approved, paid), per
    project and invoice month, own company: what the dashboard calls actual spend on
    material. Amounts incl. GST, and the basic + freight without it."""
    rows = db.execute(
        text(
            "SELECT project_id, date_trunc('month', invoice_date)::date AS month,"
            " sum(basic_paise + freight_paise) AS taxable, sum(total_paise) AS total,"
            " sum(total_paise) FILTER (WHERE status = 'paid') AS paid, count(*) AS n"
            " FROM purchase_invoices WHERE status = ANY(:s)"
            " GROUP BY project_id, month ORDER BY month, project_id"
        ),
        {"s": list(COUNTED)},
    ).all()
    return [
        {
            "project_id": str(r.project_id),
            "month": r.month.isoformat()[:7],
            "taxable_paise": int(r.taxable),
            "total_paise": int(r.total),
            "paid_paise": int(r.paid or 0),
            "invoices": int(r.n),
        }
        for r in rows
    ]


def for_vendor(db: Session) -> list[dict[str, Any]]:
    """Vendor context: this vendor's own invoices across the companies it supplies."""
    rows = db.execute(text("SELECT * FROM purchase_invoices_for_vendor()")).mappings()
    out = []
    for r in rows:
        item = dict(r)
        for k, v in item.items():
            if isinstance(v, uuid.UUID):
                item[k] = str(v)
            elif isinstance(v, date | datetime):
                item[k] = v.isoformat()
        out.append(item)
    return out


def accrual(db: Session, org_id: uuid.UUID, project_id: uuid.UUID | None = None) -> Accrual:
    """Bills & Payables' box "Delivered, not yet invoiced" (prototype): per order, the
    value of the quantity accepted at GRN less what the vendor has invoiced (any invoice not
    returned), never below zero; and what is still to be delivered on live orders.

    The value of a quantity is its share of the order's total incl. freight and GST: each
    line weighs by its basic value, so freight and GST fall where the order put them.
    """
    orders = po_listing(db, _company(org_id), tab="all", project_id=project_id)
    if not orders:
        return Accrual(0, 0)
    ids = [o["id"] for o in orders]
    received = received_by_order(db, ids)
    invoiced: dict[str, Any] = dict(
        db.execute(
            text(
                "SELECT po_id::text, sum(total_paise) FROM purchase_invoices"
                " WHERE status <> 'returned' AND po_id = ANY(CAST(:ids AS uuid[]))"
                " GROUP BY po_id"
            ),
            {"ids": ids},
        ).all()
    )
    accrued = undelivered = Decimal(0)
    for o in orders:
        basic = Decimal(o["basic_value_paise"] or 0)
        if basic <= 0:
            continue
        got = left = Decimal(0)
        for line in po_lines(db, uuid.UUID(o["id"])):
            qty = Decimal(line["quantity"])
            if qty <= 0:
                continue
            took = min(qty, Decimal(received.get(f"{o['id']}:{line['line_ref']}", 0)))
            weight = Decimal(line["basic_value_paise"]) / qty
            got += weight * took
            left += weight * (qty - took)
        total = Decimal(o["total_paise"])
        delivered = total * got / basic
        accrued += max(Decimal(0), delivered - Decimal(int(invoiced.get(o["id"], 0) or 0)))
        if o["status"] in ("issued", "acknowledged"):
            undelivered += total * left / basic
    return Accrual(_paise(accrued), _paise(undelivered))


def _paise(x: Decimal) -> int:
    return int(x.quantize(Decimal(1), rounding=ROUND_HALF_UP))
