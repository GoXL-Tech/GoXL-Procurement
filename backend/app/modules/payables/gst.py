"""GST Verification (screen 20), part 1: invoices against GSTR-2B, ITC, holds.

Sources (see migration pay_0005): screen-specifications.md §20, the reference prototype,
six-stage-journey.md ("a mismatch holds payment"), BR-504, BR-505.

Invoices come from the modules that own them through `register_gst_invoice_source`
(legacy bills here; service orders' RA-bill invoices; purchase invoices later). Payables
never reads their tables.

Status of one invoice (prototype order):
  matched            - in GSTR-2B under the vendor's GSTIN and invoice number, tax within Rs 1
  value_mismatch     - in GSTR-2B, tax differs
  gstin_cancelled /
  gstin_suspended    - not in GSTR-2B and the vendor's GSTIN is cancelled / suspended (a real
                       GSTIN check says so): ITC not allowed
  awaiting_gstr1     - not in GSTR-2B, and the vendor's GSTR-1 for that month is not due yet
                       (the 11th of the next month)
  not_in_gstr2b      - not in GSTR-2B after GSTR-1 was due
  not_checked        - no GSTR-2B uploaded yet
  reconciled_manual  - marked reconciled by hand with a reason (BR-505)
ITC eligible = tax of matched + reconciled; everything else is ITC at risk.
"GST not paid by vendor" (GSTR-3B) needs a GST data provider (GSP); vendors' filing proofs
and the vendor compliance tab are in gst_proofs.py (part 2).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.principal import Principal
from app.core.sheets import InvalidSheet, read_table
from app.modules.payables.bank import parse_amount, parse_date
from app.modules.payables.gstr2b_json import InvalidGstr2b, looks_like_json, read_gstr2b_json
from app.modules.payables.service import CAPABILITY, MODULE, InvalidPayment, _audit, project_label
from app.modules.vendors.public import CAPABILITY as VENDORS_CAPABILITY
from app.modules.vendors.public import gstin_status, party_refs
from app.platform.documents.public import InvalidDocument, store
from app.platform.entitlements.public import is_available
from app.platform.notifications.public import (
    Recipient,
    ReminderEvent,
    ScanContext,
    register_source,
)
from app.platform.organisations.public import gst_settings
from app.platform.workflow import public as workflow

IST = ZoneInfo("Asia/Kolkata")
TOLERANCE_PAISE = 100
OK = ("matched", "reconciled_manual")
HOLDABLE = ("value_mismatch", "not_in_gstr2b", "gstin_cancelled", "gstin_suspended")
LABELS = {
    "matched": "Matched",
    "value_mismatch": "Value mismatch",
    "not_in_gstr2b": "Not in GSTR-2B",
    "awaiting_gstr1": "Awaiting GSTR-1",
    "gstin_cancelled": "Vendor GSTIN cancelled (ITC not allowed)",
    "gstin_suspended": "Vendor GSTIN suspended (ITC not allowed)",
    "not_checked": "Not checked (no GSTR-2B uploaded)",
    "reconciled_manual": "Reconciled (manual)",
}


# -- invoices, offered by the modules that own them ------------------------------------------


@dataclass(frozen=True)
class GstInvoice:
    source_module: str
    subject_type: str
    subject_id: uuid.UUID
    invoice_no: str
    kind: str  # "legacy", "service", later "invoice"
    vendor_org_id: uuid.UUID
    invoice_date: date
    taxable_paise: int
    tax_paise: int
    rate_bp: int
    hsn_sac: str | None
    description: str
    project_id: uuid.UUID | None
    paid: bool
    approval_request_id: uuid.UUID | None  # its open payment approval, if any


InvoiceSource = Callable[[Session], Sequence[GstInvoice]]
_sources: dict[str, InvoiceSource] = {}


def register_gst_invoice_source(module: str, source: InvoiceSource) -> None:
    _sources[module] = source


def _legacy_invoices(db: Session) -> list[GstInvoice]:
    rows = db.execute(
        text(
            "SELECT id, invoice_no, vendor_org_id, invoice_date, amount_paise, gst_rate_bp,"
            " hsn_sac, description, project_id, status, approval_request_id"
            " FROM payables_bills WHERE status <> 'cancelled'"
        )
    ).all()
    out = []
    for r in rows:
        taxable = round(r.amount_paise * 10000 / (10000 + r.gst_rate_bp))  # prototype
        out.append(
            GstInvoice(
                MODULE,
                "bill",
                r.id,
                r.invoice_no,
                "legacy",
                r.vendor_org_id,
                r.invoice_date,
                taxable,
                r.amount_paise - taxable,
                r.gst_rate_bp,
                r.hsn_sac,
                r.description,
                r.project_id,
                r.status == "paid",
                r.approval_request_id,
            )
        )
    return out


register_gst_invoice_source(MODULE, _legacy_invoices)


def _invoices(db: Session) -> list[GstInvoice]:
    out: list[GstInvoice] = []
    for source in list(_sources.values()):
        out.extend(source(db))
    return out


# -- GSTR-2B upload --------------------------------------------------------------------------

GSTIN_COLS = ("gstin_of_supplier", "supplier_gstin", "gstin", "gstin/uin_of_supplier", "ctin")
INVOICE_COLS = ("invoice_number", "invoice_no", "invoice", "inum", "document_number")
DATE_COLS = ("invoice_date", "date", "idt", "document_date")
TAXABLE_COLS = ("taxable_value", "taxable_value_(rs)", "txval", "taxable")
TAX_COLS = (
    ("integrated_tax", "integrated_tax_(rs)", "igst", "iamt"),
    ("central_tax", "central_tax_(rs)", "cgst", "camt"),
    ("state/ut_tax", "state_tax", "state/ut_tax_(rs)", "sgst", "samt"),
)


def _pick(row: dict[str, str], names: tuple[str, ...]) -> str:
    for n in names:
        if row.get(n, "").strip():
            return row[n].strip()
    return ""


def upload_gstr2b(
    db: Session, actor: Principal, *, filename: str, data: bytes, period: str | None
) -> dict[str, Any]:
    """Upload GSTR-2B downloaded from the GST portal (JSON, Excel or CSV). Read: GSTIN of
    supplier, invoice number, invoice date, taxable value, integrated / central / state tax.
    Reconciliation runs at once."""
    if period is not None and not (len(period) == 7 and period[4] == "-"):
        raise InvalidPayment("the period is a month, like 2026-11")
    problems: list[str] = []
    is_json = looks_like_json(data)
    if is_json:
        try:
            named_rows, file_period, problems = read_gstr2b_json(data)
        except InvalidGstr2b as exc:
            raise InvalidPayment(str(exc)) from exc
        if period and file_period and period != file_period:
            raise InvalidPayment(f"this file is for {file_period}, not {period}")
        period = period or file_period
    else:
        try:
            table = read_table(data, filename)
        except InvalidSheet as exc:
            raise InvalidPayment(str(exc)) from exc
        header = set(table[0])
        if not any(c in header for c in GSTIN_COLS) or not any(c in header for c in INVOICE_COLS):
            raise InvalidPayment("GSTR-2B needs the supplier GSTIN and invoice number columns")
        named_rows = [(f"line {n}", row) for n, row in enumerate(table, start=2)]
    digest = hashlib.sha256(data).digest()
    if db.scalar(
        text("SELECT EXISTS (SELECT 1 FROM gstr2b_uploads WHERE sha256 = :h)"), {"h": digest}
    ):
        raise Conflict("this GSTR-2B file has already been uploaded")
    lines = []
    for n, (name, row) in enumerate(named_rows, start=2):
        try:
            gstin = _pick(row, GSTIN_COLS).upper()
            invoice = _pick(row, INVOICE_COLS)
            if len(gstin) != 15 or not invoice:
                raise ValueError("needs a 15-character GSTIN and an invoice number")
            raw_date = _pick(row, DATE_COLS)
            tax = sum(parse_amount(_pick(row, cols)) for cols in TAX_COLS)
            lines.append(
                {
                    "n": n,
                    "gstin": gstin,
                    "inv": invoice[:40],
                    "date": parse_date(raw_date) if raw_date else None,
                    "taxable": parse_amount(_pick(row, TAXABLE_COLS)),
                    "tax": tax,
                }
            )
        except ValueError as exc:
            problems.append(f"{name}: {exc}")
    if is_json and not lines:
        raise InvalidPayment(f"no invoice in the file could be read ({problems[0]})")
    try:
        doc = store(
            db,
            org_id=actor.org_id,
            owner_module=MODULE,
            purpose="gstr2b",
            filename=filename,
            data=data,
            subject=None,
            uploaded_by=actor.user_id,
        )
    except InvalidDocument as exc:
        raise InvalidPayment(str(exc)) from exc
    upload_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO gstr2b_uploads (id, org_id, document_id, sha256, filename, period,"
            " lines, problems, uploaded_by) VALUES (:id, :o, :d, :h, :f, :p, :n,"
            " CAST(:pr AS jsonb), :u)"
        ),
        {
            "id": upload_id,
            "o": actor.org_id,
            "d": doc.id,
            "h": digest,
            "f": filename[:255],
            "p": period,
            "n": len(lines),
            "pr": json.dumps(problems[:200]),
            "u": actor.user_id,
        },
    )
    for line in lines:
        db.execute(
            text(
                "INSERT INTO gstr2b_lines (id, org_id, upload_id, line_no, supplier_gstin,"
                " invoice_no, invoice_date, taxable_paise, tax_paise) VALUES (:id, :o, :up,"
                " :n, :g, :i, :d, :t, :x)"
            ),
            {
                "id": uuid.uuid4(),
                "o": actor.org_id,
                "up": upload_id,
                "n": line["n"],
                "g": line["gstin"],
                "i": line["inv"],
                "d": line["date"],
                "t": line["taxable"],
                "x": line["tax"],
            },
        )
    _audit(db, actor, "gstr2b_uploaded", upload_id, lines=len(lines), file=filename)
    result = reconcile(db, actor)
    return {"upload_id": upload_id, "lines": len(lines), "problems": problems, **result}


def uploads(db: Session) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT id, filename, period, lines, problems, uploaded_by, uploaded_at"
            " FROM gstr2b_uploads ORDER BY uploaded_at DESC LIMIT 100"
        )
    ).mappings()
    return [dict(r) for r in rows]


# -- reconciliation --------------------------------------------------------------------------


def _gstr1_due(invoice_date: date) -> date:
    """GSTR-1 for a month is due on the 11th of the next month (prototype)."""
    first_next = (invoice_date.replace(day=1) + timedelta(days=32)).replace(day=1)
    return first_next.replace(day=11)


def _checks(db: Session) -> dict[tuple[str, str, uuid.UUID], Any]:
    rows = db.execute(
        text(
            "SELECT source_module, subject_type, subject_id, status, note, on_hold, hold_reason,"
            " held_by, held_at, manual_note, manual_by, manual_at, tax_in_gstr2b_paise,"
            " checked_at FROM gst_invoice_checks"
        )
    ).all()
    return {(r.source_module, r.subject_type, r.subject_id): r for r in rows}


def _evaluate(
    db: Session, inv: GstInvoice, gstin: str | None, have_2b: bool, today: date
) -> tuple[str, str, int | None]:
    match = None
    if gstin:
        match = db.execute(
            text(
                "SELECT tax_paise FROM gstr2b_lines WHERE supplier_gstin = :g"
                " AND upper(btrim(invoice_no)) = upper(btrim(:i)) ORDER BY line_no LIMIT 1"
            ),
            {"g": gstin.upper(), "i": inv.invoice_no},
        ).first()
    if match is not None:
        if abs(match.tax_paise - inv.tax_paise) <= TOLERANCE_PAISE:
            return "matched", "", match.tax_paise
        return (
            "value_mismatch",
            f"GSTR-2B shows tax {match.tax_paise / 100:.2f} vs invoice {inv.tax_paise / 100:.2f}",
            match.tax_paise,
        )
    reg = gstin_status(db, inv.vendor_org_id)
    if reg in ("cancelled", "suspended"):
        return f"gstin_{reg}", f"ITC not allowed - vendor GSTIN {reg}", None
    due = _gstr1_due(inv.invoice_date)
    if today <= due:
        return (
            "awaiting_gstr1",
            f"Vendor's GSTR-1 for {inv.invoice_date:%b %Y} due {due:%d %b %Y}",
            None,
        )
    if not have_2b:
        return "not_checked", "Upload GSTR-2B to check this invoice", None
    return "not_in_gstr2b", "Invoice not found in the uploaded GSTR-2B", None


def reconcile(db: Session, actor: Principal) -> dict[str, int]:
    """Check every invoice against the uploaded GSTR-2B and keep the result. When the
    company's "GST hold" rule is on, an unpaid invoice with a problem is put on hold (a
    mismatch holds payment); a hold placed this way is lifted once it matches."""
    today = datetime.now(IST).date()
    _, hold_rule = gst_settings(db, actor.org_id)
    have_2b = bool(db.scalar(text("SELECT EXISTS (SELECT 1 FROM gstr2b_lines)")))
    invoices = _invoices(db)
    refs = party_refs(db, actor.org_id, {i.vendor_org_id for i in invoices})
    existing = _checks(db)
    counts = {"checked": 0, "matched": 0, "held_now": 0, "released_now": 0}
    for inv in invoices:
        key = (inv.source_module, inv.subject_type, inv.subject_id)
        ref = refs.get(inv.vendor_org_id)
        status, note, tax2b = _evaluate(db, inv, ref.gstin if ref else None, have_2b, today)
        prior = existing.get(key)
        if prior is not None and prior.manual_at is not None and status not in OK:
            status, note = "reconciled_manual", prior.manual_note or ""
        if prior is None:
            db.execute(
                text(
                    "INSERT INTO gst_invoice_checks (id, org_id, source_module, subject_type,"
                    " subject_id, invoice_no, status, note, tax_in_gstr2b_paise) VALUES"
                    " (:id, :o, :m, :t, :s, :i, :st, :n, :x)"
                ),
                {
                    "id": uuid.uuid4(),
                    "o": actor.org_id,
                    "m": key[0],
                    "t": key[1],
                    "s": key[2],
                    "i": inv.invoice_no,
                    "st": status,
                    "n": note or None,
                    "x": tax2b,
                },
            )
        else:
            db.execute(
                text(
                    "UPDATE gst_invoice_checks SET status = :st, note = :n,"
                    " tax_in_gstr2b_paise = :x, invoice_no = :i, checked_at = now()"
                    " WHERE source_module = :m AND subject_type = :t AND subject_id = :s"
                ),
                {
                    "st": status,
                    "n": note or None,
                    "x": tax2b,
                    "i": inv.invoice_no,
                    "m": key[0],
                    "t": key[1],
                    "s": key[2],
                },
            )
        counts["checked"] += 1
        counts["matched"] += status in OK
        held = bool(prior and prior.on_hold)
        if hold_rule and not inv.paid and status in HOLDABLE and not held:
            _set_hold(db, actor, inv, f"GST: {LABELS[status]}", automatic=True)
            counts["held_now"] += 1
        elif (
            prior is not None
            and held
            and status in OK
            and (prior.hold_reason or "").startswith("GST: ")
        ):
            _release(db, actor, inv)
            counts["released_now"] += 1
    _audit(db, actor, "gst_reconciled", actor.org_id, **counts)
    return counts


# -- holds and manual reconciliation ---------------------------------------------------------


def _find(db: Session, source_module: str, subject_type: str, subject_id: uuid.UUID) -> GstInvoice:
    for inv in _invoices(db):
        if (inv.source_module, inv.subject_type, inv.subject_id) == (
            source_module,
            subject_type,
            subject_id,
        ):
            return inv
    raise NotAvailable()


def _set_hold(
    db: Session, actor: Principal, inv: GstInvoice, reason: str, *, automatic: bool = False
) -> None:
    db.execute(
        text(
            "UPDATE gst_invoice_checks SET on_hold = true, hold_reason = :r, held_by = :u,"
            " held_at = now() WHERE source_module = :m AND subject_type = :t"
            " AND subject_id = :s"
        ),
        {
            "r": reason[:500],
            "u": None if automatic else actor.user_id,
            "m": inv.source_module,
            "t": inv.subject_type,
            "s": inv.subject_id,
        },
    )
    if inv.approval_request_id is not None:
        with contextlib.suppress(HTTPException):  # a decided request needs no hold
            workflow.set_hold(
                db, actor, inv.approval_request_id, owner_module=inv.source_module, reason=reason
            )
    _audit(
        db,
        actor,
        "gst_hold_set",
        inv.subject_id,
        invoice_no=inv.invoice_no,
        reason=reason,
        automatic=automatic,
    )


def _release(db: Session, actor: Principal, inv: GstInvoice) -> None:
    db.execute(
        text(
            "UPDATE gst_invoice_checks SET on_hold = false, hold_reason = NULL, held_by = NULL,"
            " held_at = NULL WHERE source_module = :m AND subject_type = :t AND subject_id = :s"
        ),
        {"m": inv.source_module, "t": inv.subject_type, "s": inv.subject_id},
    )
    if inv.approval_request_id is not None:
        with contextlib.suppress(HTTPException):  # a decided request needs no hold
            workflow.release_hold(
                db, actor, inv.approval_request_id, owner_module=inv.source_module
            )
    _audit(db, actor, "gst_hold_released", inv.subject_id, invoice_no=inv.invoice_no)


def _ensure_checked(db: Session, actor: Principal, inv: GstInvoice) -> Any:
    row = _checks(db).get((inv.source_module, inv.subject_type, inv.subject_id))
    if row is None:
        reconcile(db, actor)
        row = _checks(db).get((inv.source_module, inv.subject_type, inv.subject_id))
    return row


def hold(
    db: Session,
    actor: Principal,
    source_module: str,
    subject_type: str,
    subject_id: uuid.UUID,
    reason: str,
) -> dict[str, Any]:
    if not (reason or "").strip():
        raise InvalidPayment("give the reason")
    inv = _find(db, source_module, subject_type, subject_id)
    if inv.paid:
        raise Conflict("this invoice is already paid")
    row = _ensure_checked(db, actor, inv)
    if row.on_hold:
        raise Conflict("this invoice is already on GST hold")
    _set_hold(db, actor, inv, reason.strip())
    return invoice_view(db, actor, inv)


def release(
    db: Session, actor: Principal, source_module: str, subject_type: str, subject_id: uuid.UUID
) -> dict[str, Any]:
    inv = _find(db, source_module, subject_type, subject_id)
    row = _ensure_checked(db, actor, inv)
    if not row.on_hold:
        raise Conflict("this invoice is not on GST hold")
    _release(db, actor, inv)
    return invoice_view(db, actor, inv)


def mark_reconciled(
    db: Session,
    actor: Principal,
    source_module: str,
    subject_type: str,
    subject_id: uuid.UUID,
    note: str,
) -> dict[str, Any]:
    """Manual reconciliation with a reason or proof reference (e.g. an ARN or a GSTR-2B
    screenshot), kept in the history (BR-505). Releases the hold."""
    if not (note or "").strip():
        raise InvalidPayment("give the reason or proof reference")
    inv = _find(db, source_module, subject_type, subject_id)
    row = _ensure_checked(db, actor, inv)
    if row.status in OK:
        raise Conflict(f"this invoice is already {LABELS[row.status].lower()}")
    db.execute(
        text(
            "UPDATE gst_invoice_checks SET status = 'reconciled_manual', manual_note = :n,"
            " manual_by = :u, manual_at = now(), note = :n WHERE source_module = :m"
            " AND subject_type = :t AND subject_id = :s"
        ),
        {
            "n": note.strip()[:500],
            "u": actor.user_id,
            "m": source_module,
            "t": subject_type,
            "s": subject_id,
        },
    )
    _audit(
        db,
        actor,
        "gst_reconciled_manually",
        subject_id,
        invoice_no=inv.invoice_no,
        note=note.strip(),
    )
    if row.on_hold:
        _release(db, actor, inv)
    return invoice_view(db, actor, inv)


def hold_reason(
    db: Session, source_module: str, subject_type: str, subject_id: uuid.UUID
) -> str | None:
    """For the owning module before payment approval or payment (BR-504): why it is held,
    or None. A hold counts only while the company's "GST hold" rule is on (prototype)."""
    row = db.execute(
        text(
            "SELECT org_id, hold_reason FROM gst_invoice_checks WHERE source_module = :m"
            " AND subject_type = :t AND subject_id = :s AND on_hold"
        ),
        {"m": source_module, "t": subject_type, "s": subject_id},
    ).first()
    if row is None:
        return None
    _, rule_on = gst_settings(db, row.org_id)
    return str(row.hold_reason or "GST hold") if rule_on else None


# -- the screen ------------------------------------------------------------------------------


def reminder_key(vendor_org_id: uuid.UUID | str, on: date | None = None) -> str:
    """The key of a vendor's GST reminder in the Notification Center today (`_reminders`):
    "Ask vendor to file / pay GST" sends it (`POST /notifications/events/send`)."""
    return f"gst_risk:{vendor_org_id}:{(on or datetime.now(IST).date()).isoformat()}"


def _row(inv: GstInvoice, check: Any, ref: Any, company_state: str | None) -> dict[str, Any]:
    status = check.status if check else "not_checked"
    ok = status in OK
    gstin = ref.gstin if ref else None
    same_state = bool(company_state and gstin and gstin[:2] == company_state)
    return {
        "source_module": inv.source_module,
        "subject_type": inv.subject_type,
        "subject_id": inv.subject_id,
        "invoice_no": inv.invoice_no,
        "kind": inv.kind,
        "vendor_org_id": inv.vendor_org_id,
        "vendor_name": ref.name if ref else None,
        "vendor_gstin": gstin,
        "invoice_date": inv.invoice_date,
        "return_month": inv.invoice_date.strftime("%Y-%m"),
        "description": inv.description,
        "hsn_sac": inv.hsn_sac,
        "project_id": inv.project_id,
        "taxable_paise": inv.taxable_paise,
        "rate_bp": inv.rate_bp,
        "tax_paise": inv.tax_paise,
        "tax_type": "CGST+SGST" if same_state else "IGST",
        "status": status,
        "status_label": LABELS[status],
        "note": check.note if check else None,
        "tax_in_gstr2b_paise": check.tax_in_gstr2b_paise if check else None,
        "gstr1_filed": True if (check and check.tax_in_gstr2b_paise is not None) else None,
        "gstr3b_paid": None,  # needs a GST data provider (GSP)
        "itc_eligible_paise": inv.tax_paise if ok else 0,
        "itc_at_risk_paise": 0 if ok else inv.tax_paise,
        "paid": inv.paid,
        "on_hold": bool(check and check.on_hold),
        "hold_reason": check.hold_reason if check else None,
        "manual_note": check.manual_note if check else None,
        "checked_at": check.checked_at if check else None,
        # Only unpaid problem invoices are in the vendor's GST reminder.
        "reminder_key": (
            reminder_key(inv.vendor_org_id) if status in HOLDABLE and not inv.paid else None
        ),
    }


def invoice_rows(
    db: Session,
    actor: Principal,
    *,
    status: str | None = None,
    vendor_org_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    return _rows(
        db, actor.org_id, status=status, vendor_org_id=vendor_org_id, project_id=project_id
    )


def _rows(
    db: Session,
    org_id: uuid.UUID,
    *,
    status: str | None = None,
    vendor_org_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    invoices = _invoices(db)
    checks = _checks(db)
    refs = party_refs(db, org_id, {i.vendor_org_id for i in invoices})
    own_gstin, _ = gst_settings(db, org_id)
    state = own_gstin[:2] if own_gstin else None
    rows = [
        _row(
            i,
            checks.get((i.source_module, i.subject_type, i.subject_id)),
            refs.get(i.vendor_org_id),
            state,
        )
        for i in invoices
        if (vendor_org_id is None or i.vendor_org_id == vendor_org_id)
        and (project_id is None or i.project_id == project_id)
    ]
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    return sorted(rows, key=lambda r: (-r["itc_at_risk_paise"], str(r["invoice_date"])))


def invoice_view(db: Session, actor: Principal, inv: GstInvoice) -> dict[str, Any]:
    return next(
        r
        for r in invoice_rows(db, actor, vendor_org_id=inv.vendor_org_id)
        if r["subject_id"] == inv.subject_id and r["source_module"] == inv.source_module
    )


def summary(db: Session, actor: Principal, project_id: uuid.UUID | None = None) -> dict[str, Any]:
    """Counts of screen 20: ITC eligible (matched), ITC at risk, vendors to chase, payments
    on GST hold; with the vendor GST compliance and HSN-wise summary tabs."""
    rows = invoice_rows(db, actor, project_id=project_id)
    bad = [r for r in rows if r["status"] not in OK]
    vendors: dict[str, dict[str, Any]] = {}
    for r in rows:
        v = vendors.setdefault(
            str(r["vendor_org_id"]),
            {
                "vendor_org_id": r["vendor_org_id"],
                "vendor_name": r["vendor_name"],
                "vendor_gstin": r["vendor_gstin"],
                "invoices": 0,
                "taxable_paise": 0,
                "itc_at_risk_paise": 0,
                "problems": 0,
                "gstin_status": gstin_status(db, r["vendor_org_id"]),
            },
        )
        v["invoices"] += 1
        v["taxable_paise"] += r["taxable_paise"]
        v["itc_at_risk_paise"] += r["itc_at_risk_paise"]
        v["problems"] += r["status"] not in OK
    hsn: dict[str, dict[str, int]] = {}
    for r in rows:
        h = hsn.setdefault(
            r["hsn_sac"] or "-",
            {"invoices": 0, "taxable_paise": 0, "tax_paise": 0, "itc_eligible_paise": 0},
        )
        h["invoices"] += 1
        h["taxable_paise"] += r["taxable_paise"]
        h["tax_paise"] += r["tax_paise"]
        h["itc_eligible_paise"] += r["itc_eligible_paise"]
    _, rule_on = gst_settings(db, actor.org_id)
    return {
        "invoices": len(rows),
        "itc_eligible_paise": sum(r["itc_eligible_paise"] for r in rows),
        "itc_eligible_invoices": len(rows) - len(bad),
        "itc_at_risk_paise": sum(r["itc_at_risk_paise"] for r in rows),
        "itc_at_risk_invoices": len(bad),
        "unpaid_itc_at_risk_paise": sum(r["itc_at_risk_paise"] for r in bad if not r["paid"]),
        "vendors_to_chase": sum(1 for v in vendors.values() if v["problems"]),
        "payments_on_gst_hold": sum(1 for r in rows if r["on_hold"]) if rule_on else 0,
        "gst_hold_rule_on": rule_on,
        "gstr2b_uploaded": bool(db.scalar(text("SELECT EXISTS (SELECT 1 FROM gstr2b_lines)"))),
        "proofs_to_verify": int(
            db.scalar(text("SELECT count(*) FROM gst_filing_proofs WHERE status = 'submitted'"))
            or 0
        ),
        "by_vendor": sorted(vendors.values(), key=lambda v: -v["itc_at_risk_paise"]),
        "by_hsn": hsn,
    }


def by_code(db: Session, actor: Principal) -> list[dict[str, Any]]:
    """Value, tax and safe credit per HSN / SAC, the largest first."""
    found = summary(db, actor)["by_hsn"]
    rows = [{"code": None if code == "-" else code, **v} for code, v in found.items()]
    return sorted(rows, key=lambda r: -r["taxable_paise"])


# -- reminders (Notification Center "GST filing / ITC risk", prototype `gst_risk`) ----------


RISK_HIGH_PAISE = 1_00_000_00  # prototype: more than Rs 1,00,000 of ITC at risk is "High"


def _reminders(db: Session, ctx: ScanContext) -> Sequence[ReminderEvent]:
    """One reminder per vendor whose **unpaid** invoices are not in our GSTR-2B (or differ,
    or the vendor's GSTIN is cancelled / suspended): to the vendor and to Accounts, asking
    it to file / pay GST and share the ARN. Invoices still inside the vendor's GSTR-1 window
    and invoices never checked (no GSTR-2B uploaded) are left out, as in the prototype."""
    if "gst_risk" not in ctx.kinds:
        return []
    # A company without Bills & Payables or Vendor Management has no GST screen to chase.
    if not all(is_available(db, ctx.org_id, c) for c in (CAPABILITY, VENDORS_CAPABILITY)):
        return []
    by_vendor: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for r in _rows(db, ctx.org_id):
        if r["status"] in HOLDABLE and not r["paid"]:
            by_vendor.setdefault(r["vendor_org_id"], []).append(r)
    out = []
    for vendor, rows in by_vendor.items():
        name = rows[0]["vendor_name"] or "Vendor"
        risk = sum(int(r["itc_at_risk_paise"]) for r in rows)
        refs = ", ".join(r["invoice_no"] for r in rows[:3])
        reasons = " / ".join(sorted({LABELS[r["status"]] for r in rows}))
        out.append(
            ReminderEvent(
                kind="gst_risk",
                key=f"gst_risk:{vendor}:{ctx.today.isoformat()}",
                title=f"GST filing issue - {name}",
                message=f"Dear {name}, {len(rows)} of your invoices ({refs}) do not reflect"
                f" in our GSTR-2B ({reasons}). Please file / pay GST and share the ARN so"
                f" that ITC of {workflow.rupees(risk)} can be claimed. Payments are on hold"
                " until resolved.",
                recipients=(
                    Recipient("vendor", str(vendor), name),
                    Recipient("role", "accounts_finance", "Accounts / Finance"),
                ),
                priority="high" if risk > RISK_HIGH_PAISE else "medium",
                due_date=ctx.today,
                # Kept out of the message: the vendor reads that, and is not told the
                # company's project.
                project=project_label(db, [r["project_id"] for r in rows]),
                reference=rows[0]["invoice_no"],
                channels=("email", "inapp"),
                link_path="/gst",
                vendor_link_path="/gst/me",
            )
        )
    return out


# Its own source name: the bill reminders are registered as "payables" (bills.py).
register_source(f"{MODULE}.gst", ("gst_risk",), _reminders)
