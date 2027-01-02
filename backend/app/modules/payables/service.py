"""Party ledger and payments, part 1 (journey PDF screen 22; BR-506..510; ADR-0008).

Ledger sign: credit = the company owes the vendor more; debit = the company paid or
advanced. Balance payable = credits - debits (negative = advance with the vendor).

Payment flow (on-account / advance, BR-509):
  record (payables.pay) -> payment approval ladder (workflow) -> release by Accounts
  (payables.pay; mode, date, the vendor's bank account verified by this company, UTR now or
  later) -> ledger debit. The suite records payments made outside it; it never moves money.
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Callable, Iterable
from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.events import publish
from app.core.principal import Principal
from app.modules.vendors.public import party_refs, payment_account
from app.platform.audit.public import record
from app.platform.projects.public import get as get_project
from app.platform.workflow import public as workflow

MODULE = "payables"
CAPABILITY = "payables.ledger"
MODES = {
    "neft": "NEFT",
    "rtgs": "RTGS",
    "imps": "IMPS",
    "upi": "UPI",
    "cheque": "Cheque",
    "demand_draft": "Demand draft",
}
ENTRY_LABELS = {
    "opening_balance": "Opening balance",
    "payment": "Payment",
    "advance_payment": "Advance / on-account payment",
    "reversal": "Reversal",
    "bill": "Bill",
    "tds": "TDS",
    "retention_held": "Retention held",
    "retention_released": "Retention released",
    "debit_note": "Debit note",
    "credit_note": "Credit note",
}


PROJECT_LABEL_MAX = 64  # what the Notification Center keeps of a reminder's project


class InvalidPayment(ValueError):
    pass


def project_label(db: Session, project_ids: Iterable[uuid.UUID | None]) -> str | None:
    """The projects a reminder is about, as a person knows them: "code · name" for one, the
    codes for several. None when there is no project, never its id."""
    found = [p for i in dict.fromkeys(project_ids) if i and (p := get_project(db, i))]
    if not found:
        return None
    label = f"{found[0].code} · {found[0].name}"
    if len(found) > 1:
        label = ", ".join(p.code for p in found)
    return label if len(label) <= PROJECT_LABEL_MAX else label[: PROJECT_LABEL_MAX - 1] + "…"


def _clean(value: str | None, limit: int) -> str | None:
    v = (value or "").strip()
    return v[:limit] or None


def _audit(db: Session, actor: Principal, action: str, sid: Any, **data: Any) -> None:
    if action.startswith("payment"):
        subject_type = "payment"
    elif action.startswith("bank_statement"):
        subject_type = "bank_statement"
    elif action.startswith("bank_line"):
        subject_type = "bank_statement_line"
    elif action.startswith("ledger_exported"):
        subject_type = "vendor"
    elif action.startswith("gst_proof"):
        subject_type = "gst_filing_proof"
    elif action.startswith("parties_exported"):
        subject_type = "party_summary"
    else:
        subject_type = "ledger_entry"
    record(
        db,
        org_id=actor.org_id,
        action=f"payables.{action}",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type=subject_type,
        subject_id=str(sid),
        data={k: (str(v) if isinstance(v, uuid.UUID | date) else v) for k, v in data.items()},
    )


def _party(db: Session, actor: Principal, vendor_org_id: uuid.UUID) -> Any:
    ref = party_refs(db, actor.org_id, [vendor_org_id]).get(vendor_org_id)
    if ref is None:
        raise NotAvailable()
    return ref


def _entry(
    db: Session,
    actor: Principal,
    *,
    vendor_org_id: uuid.UUID,
    entry_date: date,
    entry_type: str,
    debit: int = 0,
    credit: int = 0,
    reference: str | None = None,
    particulars: str,
    note: str | None = None,
    project_id: uuid.UUID | None = None,
    source: tuple[str, uuid.UUID] | None = None,
    reverses: uuid.UUID | None = None,
) -> uuid.UUID:
    entry_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO ledger_entries (id, org_id, vendor_org_id, entry_date, entry_type,"
            " debit_paise, credit_paise, reference, particulars, note, project_id,"
            " source_type, source_id, reverses_entry_id, created_by) VALUES (:id, :o, :v,"
            " :d, :t, :dr, :cr, :ref, :p, :n, :prj, :st, :si, :rev, :u)"
        ),
        {
            "id": entry_id,
            "o": actor.org_id,
            "v": vendor_org_id,
            "d": entry_date,
            "t": entry_type,
            "dr": debit,
            "cr": credit,
            "ref": reference,
            "p": particulars[:300],
            "n": note,
            "prj": project_id,
            "st": source[0] if source else None,
            "si": source[1] if source else None,
            "rev": reverses,
            "u": actor.user_id,
        },
    )
    return entry_id


# -- opening balances ------------------------------------------------------------------------


def _live_opening(db: Session, vendor_org_id: uuid.UUID) -> Any:
    return db.execute(
        text(
            "SELECT e.id FROM ledger_entries e WHERE e.vendor_org_id = :v"
            " AND e.entry_type = 'opening_balance' AND NOT EXISTS (SELECT 1 FROM"
            " ledger_entries r WHERE r.reverses_entry_id = e.id)"
        ),
        {"v": vendor_org_id},
    ).first()


def set_opening_balance(
    db: Session,
    actor: Principal,
    *,
    vendor_org_id: uuid.UUID,
    amount_paise: int,
    direction: str,
    as_on: date,
    note: str | None,
) -> dict[str, Any]:
    """What the company already owed the vendor (`we_owe`) or had paid in advance
    (`advance`) when it started using the suite. One per vendor; a correction reverses the
    old line first."""
    _party(db, actor, vendor_org_id)
    if amount_paise <= 0:
        raise InvalidPayment("the amount must be more than zero")
    if direction not in ("we_owe", "advance"):
        raise InvalidPayment("direction must be we_owe or advance")
    if as_on > date.today():
        raise InvalidPayment("the 'as on' date cannot be in the future")
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"ob:{vendor_org_id}"})
    if _live_opening(db, vendor_org_id) is not None:
        raise Conflict("this vendor already has an opening balance; reverse it first to change it")
    owe = direction == "we_owe"
    entry_id = _entry(
        db,
        actor,
        vendor_org_id=vendor_org_id,
        entry_date=as_on,
        entry_type="opening_balance",
        credit=amount_paise if owe else 0,
        debit=0 if owe else amount_paise,
        particulars="Opening balance" + (" (amount owed)" if owe else " (advance with vendor)"),
        note=_clean(note, 500),
    )
    _audit(
        db,
        actor,
        "opening_balance_set",
        entry_id,
        vendor_org_id=vendor_org_id,
        amount_paise=amount_paise,
        direction=direction,
    )
    return {"entry_id": entry_id}


def reverse_entry(
    db: Session, actor: Principal, entry_id: uuid.UUID, reason: str
) -> dict[str, Any]:
    """Correct a ledger line by adding its mirror image. Payment lines are reversed through
    the payment (so the payment shows as reversed too)."""
    reason = (reason or "").strip()
    if not reason:
        raise InvalidPayment("give the reason for the reversal")
    row = db.execute(
        text(
            "SELECT id, vendor_org_id, entry_type, debit_paise, credit_paise, reference,"
            " project_id, source_type FROM ledger_entries WHERE id = :id"
        ),
        {"id": entry_id},
    ).first()
    if row is None:
        raise NotAvailable()
    if row.entry_type == "reversal":
        raise Conflict("a reversal cannot be reversed; record the correct entry instead")
    if row.source_type == "payment":
        raise Conflict("reverse the payment instead")
    return {"entry_id": _reverse(db, actor, row, reason)}


def _reverse(db: Session, actor: Principal, row: Any, reason: str) -> uuid.UUID:
    try:
        with db.begin_nested():
            rev = _entry(
                db,
                actor,
                vendor_org_id=row.vendor_org_id,
                entry_date=date.today(),
                entry_type="reversal",
                debit=row.credit_paise,
                credit=row.debit_paise,
                reference=row.reference,
                particulars=f"Reversal of {ENTRY_LABELS[row.entry_type].lower()}",
                note=reason[:500],
                project_id=row.project_id,
                reverses=row.id,
            )
    except IntegrityError as exc:
        raise Conflict("this entry has already been reversed") from exc
    _audit(db, actor, "entry_reversed", rev, reverses=row.id, reason=reason)
    return rev


# -- payments --------------------------------------------------------------------------------

PAYMENT_COLUMNS = (
    "id, vendor_org_id, kind, amount_paise, project_id, purpose, status,"
    " approval_request_id, paid_on, mode, bank_name, ifsc, account_last4, utr,"
    " ledger_entry_id, created_by, created_at, released_by, released_at, updated_at,"
    " bank_match, bank_match_kind, bank_line_id, bank_matched_by, bank_matched_at,"
    " bank_match_note, source_module, source_type, source_id, paid_from"
)


def _payment(db: Session, payment_id: uuid.UUID, *, lock: bool = False) -> Any:
    row = db.execute(
        text(
            f"SELECT {PAYMENT_COLUMNS} FROM payables_payments WHERE id = :id"  # noqa: S608
            + (" FOR UPDATE" if lock else "")
        ),
        {"id": payment_id},
    ).first()
    if row is None:
        raise NotAvailable()
    return row


def record_payment(
    db: Session,
    actor: Principal,
    *,
    vendor_org_id: uuid.UUID,
    amount_paise: int,
    project_id: uuid.UUID | None,
    purpose: str | None,
) -> dict[str, Any]:
    """An on-account / advance payment (BR-509). It goes through the payment approval
    ladder before Accounts may release it."""
    party = _party(db, actor, vendor_org_id)
    if party.status != "approved":
        raise Conflict("payments can be made only to vendors your company has approved")
    if amount_paise <= 0:
        raise InvalidPayment("the amount must be more than zero")
    payment_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO payables_payments (id, org_id, vendor_org_id, kind, amount_paise,"
            " project_id, purpose, created_by) VALUES (:id, :o, :v, 'on_account', :a, :p,"
            " :why, :u)"
        ),
        {
            "id": payment_id,
            "o": actor.org_id,
            "v": vendor_org_id,
            "a": amount_paise,
            "p": project_id,
            "why": _clean(purpose, 300),
            "u": actor.user_id,
        },
    )
    req = workflow.start(
        db,
        actor,
        ladder="payment",
        owner_module=MODULE,
        subject_type="payment",
        subject_id=str(payment_id),
        amount_paise=amount_paise,
        project_id=project_id,
        title=f"Advance payment to {party.name}",
    )
    status = "approved" if req["status"] == "approved" else "awaiting_approval"
    db.execute(
        text("UPDATE payables_payments SET approval_request_id = :r, status = :s WHERE id = :id"),
        {"r": req["id"], "s": status, "id": payment_id},
    )
    _audit(
        db,
        actor,
        "payment_recorded",
        payment_id,
        vendor_org_id=vendor_org_id,
        amount_paise=amount_paise,
    )
    return payment_view(db, payment_id)


def _sync_approval(db: Session, row: Any) -> str:
    """Bring the payment's status in line with its approval request."""
    if row.status not in ("awaiting_approval", "approved", "rejected"):
        return str(row.status)
    req = workflow.for_subject(
        db, owner_module=MODULE, subject_type="payment", subject_id=str(row.id)
    )
    if req is None:
        return str(row.status)
    status = {"approved": "approved", "rejected": "rejected", "withdrawn": "cancelled"}.get(
        req["status"], "awaiting_approval"
    )
    if status != row.status:
        db.execute(
            text("UPDATE payables_payments SET status = :s, updated_at = now() WHERE id = :id"),
            {"s": status, "id": row.id},
        )
    return status


def release(
    db: Session,
    actor: Principal,
    payment_id: uuid.UUID,
    *,
    paid_on: date,
    mode: str,
    utr: str | None,
) -> dict[str, Any]:
    """Accounts records that the approved payment was made (BR-506): mode, date, the
    vendor's bank account verified by this company, and the UTR if known."""
    row = _payment(db, payment_id, lock=True)
    status = _sync_approval(db, row)
    if status != "approved":
        raise Conflict(f"only an approved payment can be released (this one is {status})")
    if mode not in MODES:
        raise InvalidPayment(f"mode must be one of {', '.join(MODES)}")
    if paid_on > date.today():
        raise InvalidPayment("the payment date cannot be in the future")
    account = payment_account(
        db,
        actor.org_id,
        row.vendor_org_id,
        actor_user_id=actor.user_id,
        purpose=f"payment {payment_id}",
    )
    if account is None:
        raise Conflict(
            "the vendor has no bank account verified by your company (or is no longer"
            " approved); the payment is on hold"
        )
    party = _party(db, actor, row.vendor_org_id)
    utr = _clean(utr, 40)
    entry_id = _entry(
        db,
        actor,
        vendor_org_id=row.vendor_org_id,
        entry_date=paid_on,
        entry_type="advance_payment",
        debit=row.amount_paise,
        reference=utr,
        particulars=f"Advance payment by {MODES[mode]} to {account.bank_name}"
        f" a/c ending {account.account_number[-4:]}",
        project_id=row.project_id,
        source=("payment", payment_id),
    )
    try:
        with db.begin_nested():
            db.execute(
                text(
                    "UPDATE payables_payments SET status = 'released', paid_on = :d, mode = :m,"
                    " bank_account_id = :b, bank_name = :bn, ifsc = :ifsc, account_last4 = :l4,"
                    " utr = :utr, ledger_entry_id = :e, released_by = :u, released_at = now(),"
                    " updated_at = now() WHERE id = :id"
                ),
                {
                    "d": paid_on,
                    "m": mode,
                    "b": account.account_id,
                    "bn": account.bank_name,
                    "ifsc": account.ifsc,
                    "l4": account.account_number[-4:],
                    "utr": utr,
                    "e": entry_id,
                    "u": actor.user_id,
                    "id": payment_id,
                },
            )
    except IntegrityError as exc:
        raise Conflict("this UTR is already recorded for another payment") from exc
    _audit(
        db, actor, "payment_released", payment_id, amount_paise=row.amount_paise, mode=mode, utr=utr
    )
    publish(
        db,
        org_id=actor.org_id,
        module=MODULE,
        event_type="payables.payment_released",
        version=1,
        payload={
            "payment_id": str(payment_id),
            "vendor_org_id": str(row.vendor_org_id),
            "vendor_name": party.name,
            "amount_paise": row.amount_paise,
            "paid_on": paid_on.isoformat(),
            "utr": utr,
        },
    )
    return payment_view(db, payment_id)


def add_utr(db: Session, actor: Principal, payment_id: uuid.UUID, utr: str) -> dict[str, Any]:
    """Add (or correct) the UTR of a released payment (BR-508)."""
    row = _payment(db, payment_id, lock=True)
    if row.status != "released":
        raise Conflict("a UTR can be added only to a released payment")
    value = _clean(utr, 40)
    if value is None:
        raise InvalidPayment("give the UTR")
    try:
        with db.begin_nested():
            db.execute(
                text("UPDATE payables_payments SET utr = :u, updated_at = now() WHERE id = :id"),
                {"u": value, "id": payment_id},
            )
    except IntegrityError as exc:
        raise Conflict("this UTR is already recorded for another payment") from exc
    _audit(db, actor, "payment_utr_added", payment_id, utr=value, previous=row.utr)
    return payment_view(db, payment_id)


def cancel(
    db: Session, actor: Principal, payment_id: uuid.UUID, reason: str | None
) -> dict[str, Any]:
    """Cancel a payment that has not been released (its approval is withdrawn)."""
    row = _payment(db, payment_id, lock=True)
    status = _sync_approval(db, row)
    if status not in ("awaiting_approval", "approved", "rejected"):
        raise Conflict(f"a {status} payment cannot be cancelled")
    req = workflow.for_subject(
        db, owner_module=MODULE, subject_type="payment", subject_id=str(payment_id)
    )
    if req is not None and req["status"] in ("pending", "clarification"):
        workflow.withdraw(db, actor, req["id"], reason=reason)
    db.execute(
        text(
            "UPDATE payables_payments SET status = 'cancelled', updated_at = now() WHERE id = :id"
        ),
        {"id": payment_id},
    )
    _audit(db, actor, "payment_cancelled", payment_id, reason=_clean(reason, 500))
    return payment_view(db, payment_id)


def reverse_payment(
    db: Session, actor: Principal, payment_id: uuid.UUID, reason: str
) -> dict[str, Any]:
    """A released payment that did not go through (e.g. bounced): its ledger line is
    reversed and the payment shows as reversed."""
    reason = (reason or "").strip()
    if not reason:
        raise InvalidPayment("give the reason for the reversal")
    row = _payment(db, payment_id, lock=True)
    if row.status != "released":
        raise Conflict("only a released payment can be reversed")
    entry = db.execute(
        text(
            "SELECT id, vendor_org_id, entry_type, debit_paise, credit_paise, reference,"
            " project_id FROM ledger_entries WHERE id = :id"
        ),
        {"id": row.ledger_entry_id},
    ).first()
    _reverse(db, actor, entry, reason)
    db.execute(
        text("UPDATE payables_payments SET status = 'reversed', updated_at = now() WHERE id = :id"),
        {"id": payment_id},
    )
    _audit(db, actor, "payment_reversed", payment_id, reason=reason)
    return payment_view(db, payment_id)


def payment_view(db: Session, payment_id: uuid.UUID) -> dict[str, Any]:
    row = _payment(db, payment_id)
    out = dict(row._asdict())
    out["status"] = _sync_approval(db, row)
    out["mode_name"] = MODES.get(row.mode) if row.mode else None
    out["missing_utr"] = row.status == "released" and not row.utr
    bank = _bank_side(db, row) if row.status == "released" else None
    out["paid_from"] = row.paid_from or (bank.bank_label if bank and row.bank_line_id else None)
    # What the bank statement says left the account, when that is not what was recorded.
    differs = bank is not None and bank.amount_paise != row.amount_paise
    out["bank_amount_paise"] = bank.amount_paise if bank else None
    out["amount_differs"] = differs
    return out


def _bank_side(db: Session, row: Any) -> Any:
    """The bank line this payment is matched with, or else the one carrying its UTR."""
    return db.execute(
        text(
            "SELECT l.amount_paise, s.bank_label FROM bank_statement_lines l"
            " JOIN bank_statements s ON s.id = l.statement_id"
            " WHERE l.id = :line OR (CAST(:line AS uuid) IS NULL AND l.status = 'unmatched'"
            " AND CAST(:utr AS text) IS NOT NULL AND upper(l.reference) = upper(:utr)) LIMIT 1"
        ),
        {"line": row.bank_line_id, "utr": row.utr},
    ).first()


def set_paid_from(
    db: Session, actor: Principal, payment_id: uuid.UUID, paid_from: str
) -> dict[str, Any]:
    """Say which of the company's own accounts a payment left from."""
    row = _payment(db, payment_id, lock=True)
    if row.status != "released":
        raise Conflict("only a payment that was made has a bank account it left from")
    value = _clean(paid_from, 80)
    if value is None:
        raise InvalidPayment("name the bank account")
    db.execute(
        text("UPDATE payables_payments SET paid_from = :f, updated_at = now() WHERE id = :id"),
        {"f": value, "id": payment_id},
    )
    _audit(db, actor, "payment_account_named", payment_id, paid_from=value, previous=row.paid_from)
    return payment_view(db, payment_id)


def own_accounts(db: Session) -> list[str]:
    """The company's bank accounts as named so far, on payments and on statements."""
    return list(
        db.scalars(
            text(
                "SELECT DISTINCT name FROM (SELECT paid_from AS name FROM payables_payments"
                " UNION SELECT bank_label FROM bank_statements) x WHERE name IS NOT NULL"
                " ORDER BY name LIMIT 50"
            )
        )
    )


PAYMENT_HEADINGS = (
    *("Paid on", "Vendor", "GSTIN", "For", "Kind", "Amount (Rs)", "Mode", "Paid from"),
    *("To bank", "To account (last 4)", "UTR", "Status", "Bank match", "Amount in bank (Rs)"),
)


def payments_csv(db: Session, actor: Principal, **filters: Any) -> str:
    """The payment register as a spreadsheet, as filtered on the screen."""
    rows = list_payments(db, **filters)
    refs = party_refs(db, actor.org_id, {r["vendor_org_id"] for r in rows})
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(
        [
            "Paid on",
            "Vendor",
            "GSTIN",
            "For",
            "Kind",
            "Amount (Rs)",
            "Mode",
            "Paid from",
            "To bank",
            "To account (last 4)",
            "UTR",
            "Status",
            "Bank match",
            "Amount in bank (Rs)",
        ]
    )
    for p in rows:
        ref = refs.get(p["vendor_org_id"])
        w.writerow(
            [
                p["paid_on"] or "",
                _safe(ref.name if ref else None),
                ref.gstin if ref else "",
                _safe(p["purpose"]),
                p["kind"],
                rupees_plain(p["amount_paise"]),
                p["mode_name"] or "",
                _safe(p["paid_from"]),
                _safe(p["bank_name"]),
                p["account_last4"] or "",
                _safe(p["utr"]),
                p["status"],
                p["bank_match"] or "",
                "" if p["bank_amount_paise"] is None else rupees_plain(p["bank_amount_paise"]),
            ]
        )
    _audit(db, actor, "payments_exported", actor.org_id, rows=len(rows))
    return out.getvalue()


def list_payments(
    db: Session,
    *,
    status: str | None = None,
    vendor_org_id: uuid.UUID | None = None,
    without_utr: bool = False,
    bank_match: str | None = None,
    project_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    ids = db.scalars(
        text(
            "SELECT id FROM payables_payments"
            " WHERE (CAST(:v AS uuid) IS NULL OR vendor_org_id = :v)"
            " AND (NOT :nu OR (status = 'released' AND utr IS NULL))"
            " AND (CAST(:bm AS text) IS NULL OR (status = 'released' AND bank_match = :bm))"
            " AND (CAST(:p AS uuid) IS NULL OR project_id = :p)"
            " ORDER BY created_at DESC LIMIT 500"
        ),
        {"v": vendor_org_id, "nu": without_utr, "bm": bank_match, "p": project_id},
    ).all()
    out = [payment_view(db, i) for i in ids]
    return [p for p in out if status is None or p["status"] == status]


# -- ledger and summaries --------------------------------------------------------------------


def _lines(rows: list[Any], opening: int = 0) -> list[dict[str, Any]]:
    balance = opening
    out = []
    for r in rows:
        balance += r["credit_paise"] - r["debit_paise"]
        out.append(
            {
                **r,
                "type_name": ENTRY_LABELS.get(r["entry_type"], r["entry_type"]),
                "balance_paise": balance,
            }
        )
    return out


def party_ledger(
    db: Session,
    actor: Principal,
    vendor_org_id: uuid.UUID,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
    project_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """One vendor's ledger with a running balance (screen 22, "Party ledger")."""
    party = _party(db, actor, vendor_org_id)
    params = {"v": vendor_org_id, "p": project_id, "f": date_from, "t": date_to}
    brought = int(
        db.scalar(
            text(
                "SELECT coalesce(sum(credit_paise - debit_paise), 0) FROM ledger_entries"
                " WHERE vendor_org_id = :v AND CAST(:f AS date) IS NOT NULL"
                " AND entry_date < :f AND (CAST(:p AS uuid) IS NULL OR project_id = :p)"
            ),
            params,
        )
        or 0
    )
    rows = [
        dict(r)
        for r in db.execute(
            text(
                "SELECT id, entry_date, entry_type, reference, particulars, note, project_id,"
                " debit_paise, credit_paise, reverses_entry_id, source_type, source_id,"
                " created_by, created_at FROM ledger_entries WHERE vendor_org_id = :v"
                " AND (CAST(:f AS date) IS NULL OR entry_date >= :f)"
                " AND (CAST(:t AS date) IS NULL OR entry_date <= :t)"
                " AND (CAST(:p AS uuid) IS NULL OR project_id = :p)"
                " ORDER BY entry_date, created_at"
            ),
            params,
        ).mappings()
    ]
    lines = _lines(rows, brought)
    return {
        "vendor_org_id": vendor_org_id,
        "vendor_name": party.name,
        "vendor_code": party.vendor_code,
        "brought_forward_paise": brought,
        "lines": lines,
        "closing_balance_paise": lines[-1]["balance_paise"] if lines else brought,
    }


# Retention held back from a vendor's bills and not yet released, per vendor. It stays inside
# the payable balance (post_bill), so it is told by the module that keeps it, for one project
# when one is named.
RetentionSource = Callable[[Session, uuid.UUID | None], dict[uuid.UUID, int]]
_retention_sources: dict[str, RetentionSource] = {}


def register_retention_source(module: str, source: RetentionSource) -> None:
    """Called once by a module that holds back retention (at import time)."""
    _retention_sources[module] = source


def unregister_retention_source(module: str) -> None:
    _retention_sources.pop(module, None)


def retention_held(db: Session, project_id: uuid.UUID | None = None) -> dict[uuid.UUID, int]:
    out: dict[uuid.UUID, int] = {}
    for source in list(_retention_sources.values()):
        for vendor, paise in source(db, project_id).items():
            out[vendor] = out.get(vendor, 0) + int(paise)
    return out


def parties(
    db: Session, actor: Principal, project_id: uuid.UUID | None = None
) -> list[dict[str, Any]]:
    """Party-wise summary (screen 22): billed, paid, TDS, advance, balance payable (incl.
    retention held), last payment and payments without UTR, one line per vendor.

    Billed, paid, TDS and advance count live entries only: a reversed entry and its
    reversal both drop out, so a corrected mistake shows in neither column."""
    rows = db.execute(
        text(
            "WITH mine AS (SELECT * FROM ledger_entries"
            " WHERE CAST(:p AS uuid) IS NULL OR project_id = :p),"
            " live AS (SELECT * FROM mine e WHERE e.reverses_entry_id IS NULL"
            " AND NOT EXISTS (SELECT 1 FROM ledger_entries r WHERE r.reverses_entry_id = e.id))"
            " SELECT a.vendor_org_id, a.credits, a.debits, a.last_payment,"
            " coalesce(l.billed, 0) AS billed, coalesce(l.paid, 0) AS paid,"
            " coalesce(l.tds, 0) AS tds, coalesce(l.advance, 0) AS advance,"
            " coalesce(l.retention_paid, 0) AS retention_paid"
            " FROM (SELECT vendor_org_id, sum(credit_paise) AS credits,"
            " sum(debit_paise) AS debits, max(entry_date) FILTER (WHERE entry_type IN"
            " ('payment', 'advance_payment', 'retention_released')) AS last_payment"
            " FROM mine GROUP BY vendor_org_id) a"
            " LEFT JOIN (SELECT vendor_org_id, sum(credit_paise) AS billed,"
            " sum(debit_paise) FILTER (WHERE entry_type IN ('payment', 'advance_payment',"
            " 'retention_released')) AS paid,"
            " sum(debit_paise) FILTER (WHERE entry_type = 'tds') AS tds,"
            " sum(debit_paise) FILTER (WHERE entry_type = 'advance_payment') AS advance,"
            " sum(debit_paise) FILTER (WHERE entry_type = 'retention_released')"
            " AS retention_paid FROM live GROUP BY vendor_org_id) l"
            " ON l.vendor_org_id = a.vendor_org_id"
        ),
        {"p": project_id},
    ).all()
    no_utr: dict[uuid.UUID, int] = dict(
        db.execute(
            text(
                "SELECT vendor_org_id, count(*) FROM payables_payments"
                " WHERE status = 'released' AND utr IS NULL"
                " AND (CAST(:p AS uuid) IS NULL OR project_id = :p) GROUP BY vendor_org_id"
            ),
            {"p": project_id},
        ).all()
    )
    held = retention_held(db, project_id)
    refs = party_refs(db, actor.org_id, [r.vendor_org_id for r in rows])
    # Where the last payment went: the account the company had verified then.
    banks = {
        b.vendor_org_id: b
        for b in db.execute(
            text(
                "SELECT DISTINCT ON (vendor_org_id) vendor_org_id, bank_name, account_last4"
                " FROM payables_payments WHERE status = 'released' AND bank_name IS NOT NULL"
                " ORDER BY vendor_org_id, paid_on DESC, released_at DESC"
            )
        )
    }
    out = []
    for r in rows:
        ref = refs.get(r.vendor_org_id)
        balance = int(r.credits) - int(r.debits)
        out.append(
            {
                "vendor_org_id": r.vendor_org_id,
                "vendor_name": ref.name if ref else None,
                "vendor_code": ref.vendor_code if ref else None,
                "relationship_status": ref.status if ref else None,
                "vendor_type": ref.vendor_type if ref else None,
                "gstin": ref.gstin if ref else None,
                "pan": ref.gstin[2:12] if ref and len(ref.gstin or "") == 15 else None,
                "last_paid_to": (
                    f"{banks[r.vendor_org_id].bank_name} ··{banks[r.vendor_org_id].account_last4}"
                    if r.vendor_org_id in banks
                    else None
                ),
                "credits_paise": int(r.credits),
                "debits_paise": int(r.debits),
                "billed_paise": int(r.billed),
                "paid_paise": int(r.paid),
                "tds_paise": int(r.tds),
                "advance_payments_paise": int(r.advance),
                "retention_released_paise": int(r.retention_paid),
                "retention_held_paise": held.get(r.vendor_org_id, 0),
                "payable_paise": max(balance, 0),
                "advance_paise": max(-balance, 0),
                "last_payment_on": r.last_payment,
                "payments_without_utr": int(no_utr.get(r.vendor_org_id, 0)),
            }
        )
    return sorted(out, key=lambda p: (p["vendor_name"] or "").lower())


def parties_csv(db: Session, actor: Principal, project_id: uuid.UUID | None = None) -> str:
    """The party-wise summary as a spreadsheet (prototype "Export")."""
    rows = parties(db, actor, project_id)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(
        [
            "Party",
            "Vendor code",
            "Billed (Rs)",
            "Paid (Rs)",
            "TDS (Rs)",
            "Advance (Rs)",
            "Balance payable (Rs)",
            "Retention held (Rs)",
            "Last payment",
        ]
    )
    for p in sorted(rows, key=lambda x: -(x["payable_paise"] - x["advance_paise"])):
        w.writerow(
            [
                _safe(p["vendor_name"]),
                _safe(p["vendor_code"]),
                rupees_plain(p["billed_paise"]),
                rupees_plain(p["paid_paise"]),
                rupees_plain(p["tds_paise"]),
                rupees_plain(p["advance_payments_paise"]),
                rupees_plain(p["payable_paise"] - p["advance_paise"]),
                rupees_plain(p["retention_held_paise"]),
                p["last_payment_on"].isoformat() if p["last_payment_on"] else "",
            ]
        )
    _audit(db, actor, "parties_exported", actor.org_id, rows=len(rows))
    return out.getvalue()


def summary(db: Session, actor: Principal, project_id: uuid.UUID | None = None) -> dict[str, int]:
    """The count boxes of screen 22, including how many payments match the bank."""
    lines = parties(db, actor, project_id)
    list_payments(db)  # brings approval statuses up to date
    counts = db.execute(
        text(
            "SELECT count(*) FILTER (WHERE status IN ('released', 'reversed')) AS recorded,"
            " count(*) FILTER (WHERE status = 'released' AND utr IS NULL) AS without_utr,"
            " count(*) FILTER (WHERE status = 'awaiting_approval') AS awaiting_approval,"
            " count(*) FILTER (WHERE status = 'approved') AS ready_to_release"
            " FROM payables_payments WHERE CAST(:p AS uuid) IS NULL OR project_id = :p"
        ),
        {"p": project_id},
    ).one()
    from app.modules.payables.bank import counts as bank_counts

    return {
        **bank_counts(db, project_id),
        "total_payable_paise": sum(p["payable_paise"] for p in lines),
        "advances_paise": sum(p["advance_paise"] for p in lines),
        "tds_paise": sum(p["tds_paise"] for p in lines),
        "retention_held_paise": sum(p["retention_held_paise"] for p in lines),
        "payments_recorded": int(counts.recorded),
        "payments_without_utr": int(counts.without_utr),
        "awaiting_approval": int(counts.awaiting_approval),
        "ready_to_release": int(counts.ready_to_release),
    }


def _safe(value: Any) -> str:
    text_ = "" if value is None else str(value)
    return "'" + text_ if text_[:1] in ("=", "+", "-", "@", "\t", "\r") else text_


def rupees_plain(paise: int) -> str:
    return f"{paise / 100:.2f}"


def ledger_csv(db: Session, actor: Principal, vendor_org_id: uuid.UUID, **filters: Any) -> str:
    led = party_ledger(db, actor, vendor_org_id, **filters)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(
        [
            "Date",
            "Type",
            "Reference / UTR",
            "Particulars",
            "Debit (Rs)",
            "Credit (Rs)",
            "Balance (Rs)",
        ]
    )
    if led["brought_forward_paise"]:
        w.writerow(
            ["", "Brought forward", "", "", "", "", rupees_plain(led["brought_forward_paise"])]
        )
    for line in led["lines"]:
        w.writerow(
            [
                line["entry_date"].isoformat(),
                _safe(line["type_name"]),
                _safe(line["reference"]),
                _safe(line["particulars"]),
                rupees_plain(line["debit_paise"]) if line["debit_paise"] else "",
                rupees_plain(line["credit_paise"]) if line["credit_paise"] else "",
                rupees_plain(line["balance_paise"]),
            ]
        )
    _audit(db, actor, "ledger_exported", vendor_org_id, rows=len(led["lines"]))
    return out.getvalue()


# -- vendor side -----------------------------------------------------------------------------


def vendor_statement(db: Session, buyer_org_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = [
        dict(r)
        for r in db.execute(
            text("SELECT * FROM payables_vendor_statement(:b)"), {"b": buyer_org_id}
        ).mappings()
    ]
    # From the vendor's side: a credit (the company owes more) is money due to the vendor.
    return _lines(rows)


# -- bills and their payments, posted by the module that owns the bill -------------------------


def post_bill(
    db: Session,
    actor: Principal,
    *,
    vendor_org_id: uuid.UUID,
    entry_date: date,
    gross_paise: int,
    tds_paise: int,
    reference: str,
    particulars: str,
    project_id: uuid.UUID | None,
    source: tuple[str, uuid.UUID],
) -> list[uuid.UUID]:
    """A verified bill: the gross amount (work + GST) is owed to the vendor (credit) and the
    TDS deducted is a debit. Retention stays inside the balance until it is released."""
    _party(db, actor, vendor_org_id)
    ids = [
        _entry(
            db,
            actor,
            vendor_org_id=vendor_org_id,
            entry_date=entry_date,
            entry_type="bill",
            credit=gross_paise,
            reference=reference,
            particulars=particulars,
            project_id=project_id,
            source=source,
        )
    ]
    if tds_paise > 0:
        ids.append(
            _entry(
                db,
                actor,
                vendor_org_id=vendor_org_id,
                entry_date=entry_date,
                entry_type="tds",
                debit=tds_paise,
                reference=f"{reference}-TDS",
                particulars=f"TDS deducted on {reference}",
                project_id=project_id,
                source=source,
            )
        )
    _audit(
        db,
        actor,
        "bill_posted",
        ids[0],
        vendor_org_id=vendor_org_id,
        reference=reference,
        gross_paise=gross_paise,
        tds_paise=tds_paise,
    )
    return ids


def reverse_bill(db: Session, actor: Principal, entry_ids: list[uuid.UUID], reason: str) -> None:
    """Take a posted bill back out of the ledger (e.g. finance rejected it)."""
    for entry_id in entry_ids:
        row = db.execute(
            text(
                "SELECT id, vendor_org_id, entry_type, debit_paise, credit_paise, reference,"
                " project_id FROM ledger_entries WHERE id = :id"
            ),
            {"id": entry_id},
        ).first()
        if row is None:
            raise NotAvailable()
        _reverse(db, actor, row, reason)


def pay_bill(
    db: Session,
    actor: Principal,
    *,
    vendor_org_id: uuid.UUID,
    amount_paise: int,
    kind: str,
    paid_on: date,
    mode: str,
    utr: str | None,
    project_id: uuid.UUID | None,
    purpose: str,
    source: tuple[str, str, uuid.UUID],
    approval_request_id: uuid.UUID | None,
) -> dict[str, Any]:
    """Record a payment already approved by the owning module's finance approval: to the
    vendor's bank account verified by this company, with its ledger debit (BR-506)."""
    if kind not in ("against_bills", "retention"):
        raise InvalidPayment("kind must be against_bills or retention")
    if amount_paise <= 0:
        raise InvalidPayment("the amount must be more than zero")
    if mode not in MODES:
        raise InvalidPayment(f"mode must be one of {', '.join(MODES)}")
    if paid_on > date.today():
        raise InvalidPayment("the payment date cannot be in the future")
    payment_id = uuid.uuid4()
    account = payment_account(
        db,
        actor.org_id,
        vendor_org_id,
        actor_user_id=actor.user_id,
        purpose=f"payment {payment_id}",
    )
    if account is None:
        raise Conflict(
            "the vendor has no bank account verified by your company (or is no longer"
            " approved); the payment is on hold"
        )
    utr = _clean(utr, 40)
    label = "Retention release" if kind == "retention" else "Payment"
    entry_id = _entry(
        db,
        actor,
        vendor_org_id=vendor_org_id,
        entry_date=paid_on,
        entry_type="retention_released" if kind == "retention" else "payment",
        debit=amount_paise,
        reference=utr,
        particulars=f"{label} - {purpose} - by {MODES[mode]} to {account.bank_name}"
        f" a/c ending {account.account_number[-4:]}",
        project_id=project_id,
        source=("payment", payment_id),
    )
    try:
        with db.begin_nested():
            db.execute(
                text(
                    "INSERT INTO payables_payments (id, org_id, vendor_org_id, kind,"
                    " amount_paise, project_id, purpose, status, approval_request_id, paid_on,"
                    " mode, bank_account_id, bank_name, ifsc, account_last4, utr,"
                    " ledger_entry_id, created_by, released_by, released_at, source_module,"
                    " source_type, source_id) VALUES (:id, :o, :v, :k, :a, :p, :why,"
                    " 'released', :r, :d, :m, :b, :bn, :ifsc, :l4, :utr, :e, :u, :u, now(),"
                    " :sm, :st, :si)"
                ),
                {
                    "id": payment_id,
                    "o": actor.org_id,
                    "v": vendor_org_id,
                    "k": kind,
                    "a": amount_paise,
                    "p": project_id,
                    "why": purpose[:300],
                    "r": approval_request_id,
                    "d": paid_on,
                    "m": mode,
                    "b": account.account_id,
                    "bn": account.bank_name,
                    "ifsc": account.ifsc,
                    "l4": account.account_number[-4:],
                    "utr": utr,
                    "e": entry_id,
                    "u": actor.user_id,
                    "sm": source[0],
                    "st": source[1],
                    "si": source[2],
                },
            )
    except IntegrityError as exc:
        if "utr" in str(exc.orig):
            raise Conflict("this UTR is already recorded for another payment") from exc
        raise Conflict("this has already been paid") from exc
    _audit(
        db,
        actor,
        "payment_released",
        payment_id,
        amount_paise=amount_paise,
        mode=mode,
        utr=utr,
        kind=kind,
    )
    publish(
        db,
        org_id=actor.org_id,
        module=MODULE,
        event_type="payables.payment_released",
        version=1,
        payload={
            "payment_id": str(payment_id),
            "vendor_org_id": str(vendor_org_id),
            "amount_paise": amount_paise,
            "paid_on": paid_on.isoformat(),
            "utr": utr,
            "kind": kind,
            "source": [source[0], source[1], str(source[2])],
        },
    )
    return payment_view(db, payment_id)
