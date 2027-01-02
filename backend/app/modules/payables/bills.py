"""Bills & Payables (journey PDF screen 21; prototype "Bills & Payables").

Screen 21: total pending bills, overdue, due in the next 7 days, delivered but not yet
invoiced (accrued liability), an ageing chart, project-wise pending bills, vendor-wise
outstanding, and the list of all pending bills — "covering legacy invoices and those
raised in the suite". Action: send payment reminders.

- Legacy bills (prototype): entered by hand or imported from a sheet; posted to the Party
  Ledger as owed; paid through the payment approval ladder (BR-506) and Pay & UTR.
- Bills raised in the suite come from the modules that own them, through a bill source
  they register here (service orders now; purchase orders when they are built). Payables
  never reads their tables.
- Reminders: a reminder source for the Notification Center (bill_due, bill_overdue), sent
  to Accounts / Finance and the Procurement Manager (prototype: "sent to Accounts /
  Procurement").
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.principal import Principal
from app.core.sheets import InvalidSheet, read_table
from app.modules.payables.bank import parse_amount, parse_date
from app.modules.payables.service import (
    MODULE,
    InvalidPayment,
    _audit,
    _entry,
    _reverse,
    pay_bill,
    project_label,
)
from app.modules.vendors.public import CAPABILITY as VENDORS_CAPABILITY
from app.modules.vendors.public import party_refs
from app.platform.entitlements.public import is_available
from app.platform.notifications.public import (
    Recipient,
    ReminderEvent,
    ScanContext,
    register_source,
)
from app.platform.workflow import public as workflow

MAX_IMPORT_ROWS = 2000
IST = ZoneInfo("Asia/Kolkata")
SOON_DAYS = 7


# -- bills raised in the suite, from the modules that own them --------------------------------


@dataclass(frozen=True)
class PendingBill:
    """One unpaid bill as its owning module describes it."""

    ref: str
    kind: str  # e.g. "service" (RA bill); "invoice" (purchase) later
    vendor_org_id: uuid.UUID
    project_id: uuid.UUID | None
    description: str
    hsn_sac: str | None
    amount_paise: int  # what is still to be paid on it
    invoice_date: date
    due_date: date
    status: str
    order_ref: str | None = None
    # What to open for it: the imported bill, the purchase invoice, or the service order.
    record_id: uuid.UUID | None = None


BillSource = Callable[[Session], Sequence[PendingBill]]
_sources: dict[str, BillSource] = {}


def register_bill_source(module: str, source: BillSource) -> None:
    """Called once by a module that raises bills (at import time)."""
    _sources[module] = source


def unregister_bill_source(module: str) -> None:
    _sources.pop(module, None)


@dataclass(frozen=True)
class Accrual:
    """Goods received but not yet invoiced (accrued liability), and what is still to be
    delivered on live orders (undelivered commitments), both incl. GST."""

    accrued_paise: int
    undelivered_paise: int


# (db, org_id, project_id or None) -> Accrual
AccrualSource = Callable[[Session, uuid.UUID, uuid.UUID | None], Accrual]
_accrual_sources: dict[str, AccrualSource] = {}


def register_accrual_source(module: str, source: AccrualSource) -> None:
    """Called once by a module that knows what was received against orders."""
    _accrual_sources[module] = source


def unregister_accrual_source(module: str) -> None:
    _accrual_sources.pop(module, None)


# -- legacy bills ----------------------------------------------------------------------------

BILL_COLUMNS = (
    "id, vendor_org_id, invoice_no, invoice_date, due_date, amount_paise, description,"
    " hsn_sac, project_id, source, note, status, ledger_entry_id, approval_request_id,"
    " payment_id, created_by, created_at, updated_at"
)


def _bill(db: Session, bill_id: uuid.UUID, *, lock: bool = False) -> Any:
    row = db.execute(
        text(
            f"SELECT {BILL_COLUMNS} FROM payables_bills WHERE id = :id"  # noqa: S608
            + (" FOR UPDATE" if lock else "")
        ),
        {"id": bill_id},
    ).first()
    if row is None:
        raise NotAvailable()
    return row


def _check(
    actor: Principal,
    refs: dict[uuid.UUID, Any],
    vendor_org_id: uuid.UUID,
    invoice_no: str,
    invoice_date: date,
    due_date: date,
    amount_paise: int,
    description: str,
    hsn_sac: str | None,
) -> dict[str, Any]:
    if vendor_org_id not in refs:
        raise InvalidPayment("not a vendor of your company")
    number = (invoice_no or "").strip()
    if not number:
        raise InvalidPayment("give the invoice number")
    if invoice_date > date.today():
        raise InvalidPayment("the invoice date cannot be in the future")
    if due_date < invoice_date:
        raise InvalidPayment("the due date is before the invoice date")
    if amount_paise <= 0:
        raise InvalidPayment("the amount must be more than zero")
    code = (hsn_sac or "").strip() or None
    if code is not None and not (code.isdigit() and 4 <= len(code) <= 8):
        raise InvalidPayment("HSN / SAC must be 4 to 8 digits")
    if not (description or "").strip():
        raise InvalidPayment("say what the bill is for")
    return {"invoice_no": number[:40], "hsn_sac": code, "description": description.strip()[:300]}


def _insert(
    db: Session,
    actor: Principal,
    *,
    vendor_org_id: uuid.UUID,
    invoice_date: date,
    due_date: date,
    amount_paise: int,
    project_id: uuid.UUID | None,
    note: str | None,
    source: str,
    clean: dict[str, Any],
    gst_rate_bp: int = 1800,
) -> uuid.UUID:
    bill_id = uuid.uuid4()
    entry_id = _entry(
        db,
        actor,
        vendor_org_id=vendor_org_id,
        entry_date=invoice_date,
        entry_type="bill",
        credit=amount_paise,
        reference=clean["invoice_no"],
        particulars=f"Invoice {clean['invoice_no']} - {clean['description']}"[:300],
        project_id=project_id,
        source=("bill", bill_id),
    )
    try:
        with db.begin_nested():
            db.execute(
                text(
                    "INSERT INTO payables_bills (id, org_id, vendor_org_id, invoice_no,"
                    " invoice_date, due_date, amount_paise, description, hsn_sac, project_id,"
                    " source, note, ledger_entry_id, created_by, gst_rate_bp) VALUES (:id, :o, :v,"
                    " :no, :d, :due, :a, :desc, :hsn, :p, :src, :note, :e, :u, :rate)"
                ),
                {
                    "id": bill_id,
                    "o": actor.org_id,
                    "v": vendor_org_id,
                    "no": clean["invoice_no"],
                    "d": invoice_date,
                    "due": due_date,
                    "a": amount_paise,
                    "desc": clean["description"],
                    "hsn": clean["hsn_sac"],
                    "p": project_id,
                    "src": source,
                    "note": (note or "").strip()[:500] or None,
                    "e": entry_id,
                    "u": actor.user_id,
                    "rate": gst_rate_bp,
                },
            )
    except IntegrityError as exc:
        raise Conflict(f"invoice {clean['invoice_no']} of this vendor is already recorded") from exc
    return bill_id


def add_bill(
    db: Session,
    actor: Principal,
    *,
    vendor_org_id: uuid.UUID,
    invoice_no: str,
    invoice_date: date,
    amount_paise: int,
    description: str,
    due_date: date | None = None,
    credit_days: int | None = None,
    hsn_sac: str | None = None,
    gst_rate_bp: int = 1800,
    project_id: uuid.UUID | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """A legacy (or otherwise outside-the-suite) invoice, entered by hand."""
    refs = party_refs(db, actor.org_id, [vendor_org_id])
    if due_date is None:
        due_date = invoice_date + timedelta(days=credit_days if credit_days is not None else 30)
    clean = _check(
        actor,
        refs,
        vendor_org_id,
        invoice_no,
        invoice_date,
        due_date,
        amount_paise,
        description,
        hsn_sac,
    )
    bill_id = _insert(
        db,
        actor,
        vendor_org_id=vendor_org_id,
        invoice_date=invoice_date,
        due_date=due_date,
        amount_paise=amount_paise,
        project_id=project_id,
        note=note,
        source="entered",
        clean=clean,
        gst_rate_bp=gst_rate_bp,
    )
    _audit(
        db,
        actor,
        "bill_entered",
        bill_id,
        invoice_no=clean["invoice_no"],
        amount_paise=amount_paise,
    )
    return bill_view(db, bill_id)


SITE_PURCHASE_CREDIT_DAYS = 15  # prototype: a site bill falls due 15 days after its date


def add_site_purchase_bill(
    db: Session,
    actor: Principal,
    *,
    vendor_org_id: uuid.UUID,
    invoice_no: str,
    invoice_date: date,
    amount_paise: int,
    description: str,
    gst_rate_bp: int,
    project_id: uuid.UUID | None,
    note: str | None = None,
    hsn_sac: str | None = None,
) -> dict[str, Any]:
    """A site purchase's bill, sent by Receive Material (BR-406): an ordinary bill for
    Accounts, due 15 days after its date. The caller has already checked that the person
    may record site purchases; the same invoice number of the same vendor is refused."""
    refs = party_refs(db, actor.org_id, [vendor_org_id])
    due_date = invoice_date + timedelta(days=SITE_PURCHASE_CREDIT_DAYS)
    clean = _check(
        actor,
        refs,
        vendor_org_id,
        invoice_no,
        invoice_date,
        due_date,
        amount_paise,
        description,
        hsn_sac,
    )
    bill_id = _insert(
        db,
        actor,
        vendor_org_id=vendor_org_id,
        invoice_date=invoice_date,
        due_date=due_date,
        amount_paise=amount_paise,
        project_id=project_id,
        note=note,
        source="site",
        clean=clean,
        gst_rate_bp=gst_rate_bp,
    )
    _audit(
        db,
        actor,
        "bill_from_site_purchase",
        bill_id,
        invoice_no=clean["invoice_no"],
        amount_paise=amount_paise,
    )
    return bill_view(db, bill_id)


IMPORT_COLUMNS = {
    "invoice_no": ("invoice_no", "invoice_number", "bill_no", "invoice"),
    "vendor_gstin": ("vendor_gstin", "gstin", "supplier_gstin"),
    "invoice_date": ("invoice_date", "bill_date", "date"),
    "amount": ("amount", "invoice_amount", "total", "amount_(rs)", "amount_rs"),
    "due_date": ("due_date",),
    "credit_days": ("credit_days", "payment_days"),
    "description": ("description", "particulars", "for", "item"),
    "hsn_sac": ("hsn", "sac", "hsn_sac", "hsn/sac"),
    "gst_rate": ("gst_rate", "gst_%", "gst_rate_%", "gst_rate_(%)"),
}


def _col(row: dict[str, str], key: str) -> str:
    for name in IMPORT_COLUMNS[key]:
        if row.get(name, "").strip():
            return row[name].strip()
    return ""


def _rate(raw: str) -> int:
    """'18' or '18%' -> 1800 basis points; blank -> 18% (prototype)."""
    value = raw.replace("%", "").strip()
    if not value:
        return 1800
    bp = round(float(value) * 100)
    if not 0 <= bp <= 2800:
        raise ValueError(f"GST rate {raw!r} is not between 0 and 28%")
    return bp


def import_bills(
    db: Session, actor: Principal, *, filename: str, data: bytes, confirm: bool
) -> dict[str, Any]:
    """Import legacy invoices from a sheet. Columns: invoice no, vendor GSTIN, invoice
    date, amount, and due date or credit days (default 30); description and HSN / SAC
    optional. All or nothing: with `confirm` false (or any row wrong) nothing is saved and
    the report says what each row would do."""
    try:
        table = read_table(data, filename)
    except InvalidSheet as exc:
        raise InvalidPayment(str(exc)) from exc
    if len(table) > MAX_IMPORT_ROWS:
        raise InvalidPayment(f"at most {MAX_IMPORT_ROWS} bills in one file")
    refs = party_refs(db, actor.org_id)
    by_gstin = {r.gstin.upper(): r for r in refs.values()}
    ready: list[dict[str, Any]] = []
    problems: list[str] = []
    for n, row in enumerate(table, start=2):
        try:
            gstin = _col(row, "vendor_gstin").upper()
            ref = by_gstin.get(gstin)
            if ref is None:
                raise InvalidPayment(f"no vendor of your company has GSTIN {gstin or '(blank)'}")
            invoice_date = parse_date(_col(row, "invoice_date"))
            raw_due, raw_days = _col(row, "due_date"), _col(row, "credit_days")
            due = (
                parse_date(raw_due)
                if raw_due
                else invoice_date + timedelta(days=int(raw_days or 30))
            )
            amount = parse_amount(_col(row, "amount"))
            description = _col(row, "description") or f"Invoice {_col(row, 'invoice_no')}"
            clean = _check(
                actor,
                refs,
                ref.vendor_org_id,
                _col(row, "invoice_no"),
                invoice_date,
                due,
                amount,
                description,
                _col(row, "hsn_sac"),
            )
            ready.append(
                {
                    "line": n,
                    "vendor": ref,
                    "invoice_date": invoice_date,
                    "due": due,
                    "amount": amount,
                    "clean": clean,
                    "rate": _rate(_col(row, "gst_rate")),
                }
            )
        except (InvalidPayment, ValueError) as exc:
            problems.append(f"line {n}: {exc}")
    seen: set[tuple[uuid.UUID, str]] = set()
    for r in ready:
        key = (r["vendor"].vendor_org_id, r["clean"]["invoice_no"].upper())
        if key in seen:
            problems.append(f"line {r['line']}: invoice {r['clean']['invoice_no']} appears twice")
        seen.add(key)
    report = {
        "rows": len(table),
        "ready": len(ready),
        "problems": problems,
        "total_paise": sum(r["amount"] for r in ready),
        "saved": False,
    }
    if problems or not confirm:
        return report
    try:
        with db.begin_nested():
            for r in ready:
                _insert(
                    db,
                    actor,
                    vendor_org_id=r["vendor"].vendor_org_id,
                    invoice_date=r["invoice_date"],
                    due_date=r["due"],
                    amount_paise=r["amount"],
                    project_id=None,
                    note=None,
                    source="imported",
                    clean=r["clean"],
                    gst_rate_bp=r["rate"],
                )
    except Conflict as exc:
        return {**report, "problems": [str(exc)]}
    _audit(db, actor, "bills_imported", actor.org_id, rows=len(ready), file=filename)
    return {**report, "saved": True}


def _sync(db: Session, row: Any) -> str:
    if row.status != "awaiting_approval":
        return str(row.status)
    req = workflow.for_subject(db, owner_module=MODULE, subject_type="bill", subject_id=str(row.id))
    if req is None:
        return str(row.status)
    status = {"approved": "approved", "rejected": "pending", "withdrawn": "pending"}.get(
        req["status"], "awaiting_approval"
    )
    if status != row.status:
        db.execute(
            text("UPDATE payables_bills SET status = :s, updated_at = now() WHERE id = :id"),
            {"s": status, "id": row.id},
        )
    return status


def _not_on_gst_hold(db: Session, bill_id: uuid.UUID) -> None:
    from app.modules.payables.gst import hold_reason

    reason = hold_reason(db, MODULE, "bill", bill_id)
    if reason:
        raise Conflict(f"payment is on GST hold: {reason}")


def request_payment(db: Session, actor: Principal, bill_id: uuid.UUID) -> dict[str, Any]:
    """Send the bill to the payment approval ladder (BR-506)."""
    row = _bill(db, bill_id, lock=True)
    _not_on_gst_hold(db, bill_id)
    if _sync(db, row) != "pending":
        raise Conflict(
            f"only a pending bill can go for payment approval (this one is {row.status})"
        )
    refs = party_refs(db, actor.org_id, [row.vendor_org_id])
    name = refs[row.vendor_org_id].name if row.vendor_org_id in refs else "vendor"
    existing = workflow.for_subject(
        db, owner_module=MODULE, subject_type="bill", subject_id=str(bill_id)
    )
    if existing is not None and existing["status"] in ("rejected", "clarification"):
        req = workflow.resubmit(db, actor, existing["id"], amount_paise=row.amount_paise)
    else:
        req = workflow.start(
            db,
            actor,
            ladder="payment",
            owner_module=MODULE,
            subject_type="bill",
            subject_id=str(bill_id),
            amount_paise=row.amount_paise,
            project_id=row.project_id,
            title=f"Bill {row.invoice_no} - {name}",
        )
    status = "approved" if req["status"] == "approved" else "awaiting_approval"
    db.execute(
        text(
            "UPDATE payables_bills SET status = :s, approval_request_id = :r, updated_at = now()"
            " WHERE id = :id"
        ),
        {"s": status, "r": req["id"], "id": bill_id},
    )
    _audit(db, actor, "bill_payment_requested", bill_id)
    return bill_view(db, bill_id)


def pay(
    db: Session,
    actor: Principal,
    bill_id: uuid.UUID,
    *,
    paid_on: date,
    mode: str,
    utr: str | None,
) -> dict[str, Any]:
    row = _bill(db, bill_id, lock=True)
    _not_on_gst_hold(db, bill_id)
    status = _sync(db, row)
    if status != "approved":
        raise Conflict(f"only an approved bill can be paid (this one is {status})")
    payment = pay_bill(
        db,
        actor,
        vendor_org_id=row.vendor_org_id,
        amount_paise=row.amount_paise,
        kind="against_bills",
        paid_on=paid_on,
        mode=mode,
        utr=utr,
        project_id=row.project_id,
        purpose=f"invoice {row.invoice_no}",
        source=(MODULE, "bill", bill_id),
        approval_request_id=row.approval_request_id,
    )
    db.execute(
        text(
            "UPDATE payables_bills SET status = 'paid', payment_id = :p, updated_at = now()"
            " WHERE id = :id"
        ),
        {"p": payment["id"], "id": bill_id},
    )
    _audit(db, actor, "bill_paid", bill_id, payment_id=payment["id"])
    return bill_view(db, bill_id)


def cancel(db: Session, actor: Principal, bill_id: uuid.UUID, reason: str) -> dict[str, Any]:
    """A wrong or duplicate bill: its ledger line is reversed, nothing is deleted."""
    if not (reason or "").strip():
        raise InvalidPayment("give the reason")
    row = _bill(db, bill_id, lock=True)
    status = _sync(db, row)
    if status not in ("pending", "approved", "awaiting_approval"):
        raise Conflict(f"a {status} bill cannot be cancelled")
    req = workflow.for_subject(
        db, owner_module=MODULE, subject_type="bill", subject_id=str(bill_id)
    )
    if req is not None and req["status"] in ("pending", "clarification"):
        workflow.withdraw(db, actor, req["id"], reason=reason)
    entry = db.execute(
        text(
            "SELECT id, vendor_org_id, entry_type, debit_paise, credit_paise, reference,"
            " project_id FROM ledger_entries WHERE id = :id"
        ),
        {"id": row.ledger_entry_id},
    ).first()
    _reverse(db, actor, entry, reason.strip())
    db.execute(
        text("UPDATE payables_bills SET status = 'cancelled', updated_at = now() WHERE id = :id"),
        {"id": bill_id},
    )
    _audit(db, actor, "bill_cancelled", bill_id, reason=reason)
    return bill_view(db, bill_id)


def bill_view(db: Session, bill_id: uuid.UUID) -> dict[str, Any]:
    row = _bill(db, bill_id)
    out = dict(row._asdict())
    out["status"] = _sync(db, row)
    return out


# -- the Bills & Payables screen --------------------------------------------------------------


def _legacy_pending(db: Session) -> list[PendingBill]:
    rows = db.execute(
        text(
            f"SELECT {BILL_COLUMNS} FROM payables_bills"  # noqa: S608
            " WHERE status NOT IN ('paid', 'cancelled')"
        )
    ).all()
    return [
        PendingBill(
            ref=r.invoice_no,
            kind="legacy",
            vendor_org_id=r.vendor_org_id,
            project_id=r.project_id,
            description=r.description,
            hsn_sac=r.hsn_sac,
            amount_paise=r.amount_paise,
            invoice_date=r.invoice_date,
            due_date=r.due_date,
            status=_sync(db, r),
            record_id=r.id,
        )
        for r in rows
    ]


def pending(
    db: Session,
    actor: Principal,
    *,
    project_id: uuid.UUID | None = None,
    vendor_org_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    """Every unpaid bill, most overdue first."""
    bills: list[PendingBill] = _legacy_pending(db)
    for source in list(_sources.values()):
        bills.extend(source(db))
    today = datetime.now(IST).date()  # the business day in India
    refs = party_refs(db, actor.org_id, {b.vendor_org_id for b in bills})
    out = []
    for b in bills:
        if project_id is not None and b.project_id != project_id:
            continue
        if vendor_org_id is not None and b.vendor_org_id != vendor_org_id:
            continue
        ref = refs.get(b.vendor_org_id)
        out.append(
            {
                "ref": b.ref,
                "record_id": b.record_id,
                "kind": b.kind,
                "vendor_org_id": b.vendor_org_id,
                "vendor_name": ref.name if ref else None,
                "project_id": b.project_id,
                "description": b.description,
                "hsn_sac": b.hsn_sac,
                "amount_paise": b.amount_paise,
                "invoice_date": b.invoice_date,
                "due_date": b.due_date,
                "days_overdue": (today - b.due_date).days,
                "status": b.status,
                "order_ref": b.order_ref,
                # The key of today's reminder, where the company's lead days allow one.
                "reminder_key": _key(b, today) if b.due_date <= today else None,
            }
        )
    return sorted(out, key=lambda x: -x["days_overdue"])


def summary(db: Session, actor: Principal, project_id: uuid.UUID | None = None) -> dict[str, Any]:
    """Screen 21's boxes, ageing chart, project-wise and vendor-wise totals."""
    rows = pending(db, actor, project_id=project_id)

    def total(xs: list[dict[str, Any]]) -> int:
        return sum(x["amount_paise"] for x in xs)

    over = [x for x in rows if x["days_overdue"] > 0]
    soon = [x for x in rows if -SOON_DAYS <= x["days_overdue"] <= 0]
    projects: dict[str, dict[str, int]] = {}
    vendors: dict[str, dict[str, Any]] = {}
    for x in rows:
        p = projects.setdefault(
            str(x["project_id"]) if x["project_id"] else "none",
            {"bills": 0, "pending_paise": 0, "overdue_paise": 0, "due_7_days_paise": 0},
        )
        p["bills"] += 1
        p["pending_paise"] += x["amount_paise"]
        if x["days_overdue"] > 0:
            p["overdue_paise"] += x["amount_paise"]
        elif x["days_overdue"] >= -SOON_DAYS:
            p["due_7_days_paise"] += x["amount_paise"]
        v = vendors.setdefault(
            str(x["vendor_org_id"]),
            {
                "vendor_org_id": x["vendor_org_id"],
                "vendor_name": x["vendor_name"],
                "outstanding_paise": 0,
            },
        )
        v["outstanding_paise"] += x["amount_paise"]
    grand = total(rows)
    accruals = [src(db, actor.org_id, project_id) for src in list(_accrual_sources.values())]
    vendor_list = sorted(vendors.values(), key=lambda v: -v["outstanding_paise"])
    for v in vendor_list:
        v["share_pct"] = round(v["outstanding_paise"] * 100 / grand, 1) if grand else 0
    return {
        "total_pending_paise": grand,
        "pending_bills": len(rows),
        "overdue_paise": total(over),
        "overdue_bills": len(over),
        "due_7_days_paise": total(soon),
        "due_7_days_bills": len(soon),
        # Delivered but not yet invoiced, from the module that matches goods receipts
        # with invoices; unknown (never zero) when no such module is installed.
        "accrued_liability_paise": (sum(a.accrued_paise for a in accruals) if accruals else None),
        "undelivered_commitments_paise": (
            sum(a.undelivered_paise for a in accruals) if accruals else None
        ),
        "ageing_paise": {
            "not_yet_due": total([x for x in rows if x["days_overdue"] <= 0]),
            "1_30_days_late": total([x for x in rows if 0 < x["days_overdue"] <= 30]),
            "31_60_days_late": total([x for x in rows if 30 < x["days_overdue"] <= 60]),
            "over_60_days_late": total([x for x in rows if x["days_overdue"] > 60]),
        },
        "by_project": projects,
        "by_vendor": vendor_list,
    }


# -- payment reminders (Notification Center) ---------------------------------------------------

REMINDER_TO = (
    Recipient("role", "accounts_finance", "Accounts / Finance"),
    Recipient("role", "procurement_manager", "Procurement Manager"),
)


VERY_LATE_DAYS = 30
PLACES = {"legacy": "/payables/{}", "invoice": "/invoices/{}", "service": "/service-orders/{}"}


def _day(on: date) -> str:
    return on.strftime("%d %b %Y")


def _short(paise: int) -> str:
    """Rs 48.50 L, as the screens write an amount."""
    for size, name in ((1_000_000_000, "Cr"), (10_000_000, "L")):
        if paise >= size:
            return f"\u20b9{paise / size:.2f} {name}"
    return f"\u20b9{paise / 100:,.0f}"


def _key(b: PendingBill, on: date) -> str:
    kind = "bill_overdue" if b.due_date < on else "bill_due"
    return f"{kind}:{b.kind}:{b.ref}:{on.isoformat()}"


def _reminders(db: Session, ctx: ScanContext) -> Sequence[ReminderEvent]:
    lead = int(ctx.lead_days.get("bill", 5))
    bills: list[PendingBill] = _legacy_pending(db)
    for source in list(_sources.values()):
        bills.extend(source(db))
    if not bills:
        return []
    # A company without the vendor module still has its bills reminded, without the name.
    known = is_available(db, ctx.org_id, VENDORS_CAPABILITY)
    names = party_refs(db, ctx.org_id, {b.vendor_org_id for b in bills}) if known else {}
    projects: dict[uuid.UUID | None, str | None] = {}
    out = []
    for b in bills:
        late = (ctx.today - b.due_date).days
        if late > 0 and "bill_overdue" in ctx.kinds:
            kind, prio = "bill_overdue", "high" if late > VERY_LATE_DAYS else "medium"
            title = f"Overdue bill {b.ref} - {_short(b.amount_paise)}"
        elif 0 <= -late <= lead and "bill_due" in ctx.kinds:
            kind, prio = "bill_due", "low"
            title = f"Bill due {_day(b.due_date)} - {b.ref}"
        else:
            continue
        if b.project_id not in projects:
            projects[b.project_id] = project_label(db, [b.project_id])
        vendor = names[b.vendor_org_id].name if b.vendor_org_id in names else "the vendor"
        what = f"Bill {b.ref} from {vendor} for {b.description} ({_short(b.amount_paise)})"
        days = f"{abs(late)} day{'' if abs(late) == 1 else 's'}"
        out.append(
            ReminderEvent(
                kind=kind,
                key=_key(b, ctx.today),
                title=title[:200],
                message=(
                    f"{what} was due on {_day(b.due_date)} and is {days} overdue. Please"
                    " release the payment or record the dispute."
                    if late > 0
                    else f"{what} is due on {_day(b.due_date)}"
                    f" ({'today' if late == 0 else f'in {days}'}). Please schedule the payment."
                ),
                recipients=REMINDER_TO,
                priority=prio,
                due_date=b.due_date,
                project=projects[b.project_id],
                reference=b.ref,
                channels=("inapp", "email"),
                link_path=PLACES[b.kind].format(b.record_id) if b.kind in PLACES else "/payables",
            )
        )
    return out


register_source(MODULE, ("bill_due", "bill_overdue"), _reminders)
