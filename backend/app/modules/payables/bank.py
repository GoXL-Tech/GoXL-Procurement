"""Bank statements and matching payments with the bank (Party Ledger part 2).

Journey PDF screen 22: "Upload bank statement (Excel/CSV with UTR/reference, debit amount,
date); Match payments; Mark matched". Only money going out (debits) is kept.

Automatic matching, in this order, only for released payments not yet matched:
1. By UTR: the line's reference (or its narration) holds the payment's UTR and the amounts
   are equal.
2. By amount and date: the payment has no UTR, the amount is equal and the bank date is
   within 3 days of the payment date, and there is exactly one such pair. The line's
   reference then becomes the payment's UTR (if not used elsewhere).
Anything else is left for Accounts to match by hand, ignore (not a vendor payment), or mark
matched without a line (e.g. confirmed by the bank another way, with a note).
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.principal import Principal
from app.core.sheets import InvalidSheet, read_table
from app.modules.payables.service import MODULE, InvalidPayment, _audit
from app.platform.documents.public import InvalidDocument, store

DATE_WINDOW_DAYS = 3
DATE_COLUMNS = ("date", "txn_date", "transaction_date", "tran_date", "value_date", "posting_date")
DEBIT_COLUMNS = ("debit", "debit_amount", "withdrawal", "withdrawal_amt", "withdrawals", "dr",
                 "debit_amt", "amount_debited")  # fmt: skip
AMOUNT_COLUMNS = ("amount", "txn_amount", "transaction_amount")
DRCR_COLUMNS = ("dr/cr", "dr_cr", "type", "cr/dr", "debit/credit")
REFERENCE_COLUMNS = ("utr", "utr_no", "reference", "reference_no", "ref", "ref_no",
                     "chq/ref_no", "chq_/_ref_no", "cheque/ref_no", "chq_no", "cheque_no",
                     "transaction_id")  # fmt: skip
NARRATION_COLUMNS = ("narration", "description", "particulars", "remarks", "details")
DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%m-%y", "%d/%m/%y", "%d-%b-%Y",
                "%d %b %Y", "%d-%b-%y", "%d.%m.%Y", "%Y/%m/%d")  # fmt: skip
EXCEL_EPOCH = date(1899, 12, 30)
_SPACES = re.compile(r"\s+")


def _norm(value: str | None) -> str:
    return _SPACES.sub("", (value or "")).upper()


def _pick(row: dict[str, str], names: tuple[str, ...]) -> str:
    for name in names:
        if row.get(name, "").strip():
            return row[name].strip()
    return ""


def _has(header: set[str], names: tuple[str, ...]) -> bool:
    return any(n in header for n in names)


def parse_date(value: str) -> date:
    v = value.strip()
    if re.fullmatch(r"\d{4,5}(\.0+)?", v):  # an Excel date stored as a day number
        return EXCEL_EPOCH + timedelta(days=int(float(v)))
    v = v.split(" ")[0] if re.match(r"\d{4}-\d{2}-\d{2} ", v) else v
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"unreadable date {value!r}")


def parse_amount(value: str) -> int:
    """'1,23,456.70' / '₹ 500' / 'INR 12.5' -> paise. Blank -> 0."""
    v = value.replace(",", "").replace("₹", "").replace("INR", "").replace("Rs.", "").strip()
    if not v:
        return 0
    try:
        amount = Decimal(v)
    except InvalidOperation as exc:
        raise ValueError(f"unreadable amount {value!r}") from exc
    return int((abs(amount) * 100).to_integral_value())


def read_statement(data: bytes, filename: str) -> tuple[list[dict[str, Any]], int, list[str], int]:
    """(debit lines, rows skipped, problems, rows read). Problems are reported, never
    guessed."""
    try:
        table = read_table(data, filename)
    except InvalidSheet as exc:
        raise InvalidPayment(str(exc)) from exc
    header = set(table[0])
    if not _has(header, DATE_COLUMNS):
        raise InvalidPayment("the statement needs a date column (e.g. 'Date' or 'Value Date')")
    if not (_has(header, DEBIT_COLUMNS) or _has(header, AMOUNT_COLUMNS)):
        raise InvalidPayment("the statement needs a debit amount column (e.g. 'Debit')")
    lines: list[dict[str, Any]] = []
    problems: list[str] = []
    skipped = 0
    for n, row in enumerate(table, start=2):  # line 1 is the header
        try:
            if _has(header, DEBIT_COLUMNS):
                amount = parse_amount(_pick(row, DEBIT_COLUMNS))
            else:
                drcr = _pick(row, DRCR_COLUMNS).lower()
                raw = _pick(row, AMOUNT_COLUMNS)
                negative = raw.strip().startswith("-")
                is_debit = drcr.startswith("d") or (not drcr and negative)
                amount = parse_amount(raw) if is_debit else 0
            if amount == 0:
                skipped += 1  # money in, or a blank amount
                continue
            txn_date = parse_date(_pick(row, DATE_COLUMNS))
        except ValueError as exc:
            problems.append(f"line {n}: {exc}")
            continue
        lines.append(
            {
                "line_no": n,
                "txn_date": txn_date,
                "amount_paise": amount,
                "reference": _pick(row, REFERENCE_COLUMNS)[:80] or None,
                "narration": _pick(row, NARRATION_COLUMNS)[:500] or None,
            }
        )
    return lines, skipped, problems, len(table)


def upload(
    db: Session, actor: Principal, *, filename: str, data: bytes, bank_label: str | None
) -> dict[str, Any]:
    lines, skipped, problems, rows_read = read_statement(data, filename)
    digest = hashlib.sha256(data).digest()
    if db.scalar(text("SELECT EXISTS (SELECT 1 FROM bank_statements WHERE sha256 = :h)"),
                 {"h": digest}):  # fmt: skip
        raise Conflict("this statement file has already been uploaded")
    try:
        doc = store(
            db,
            org_id=actor.org_id,
            owner_module=MODULE,
            purpose="bank_statement",
            filename=filename,
            data=data,
            subject=None,
            uploaded_by=actor.user_id,
        )
    except InvalidDocument as exc:
        raise InvalidPayment(str(exc)) from exc
    statement_id = uuid.uuid4()
    kept = []
    for line in lines:
        same = db.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM bank_statement_lines WHERE txn_date = :d"
                " AND amount_paise = :a AND upper(reference) IS NOT DISTINCT FROM upper(:r))"
            ),
            {"d": line["txn_date"], "a": line["amount_paise"], "r": line["reference"]},
        )
        if same:
            problems.append(f"line {line['line_no']}: already in an earlier statement, skipped")
            continue
        kept.append(line)
    db.execute(
        text(
            "INSERT INTO bank_statements (id, org_id, document_id, filename, sha256, bank_label,"
            " rows_read, lines_kept, skipped, problems, uploaded_by) VALUES (:id, :o, :d, :f,"
            " :h, :b, :rr, :k, :s, CAST(:p AS jsonb), :u)"
        ),
        {
            "id": statement_id,
            "o": actor.org_id,
            "d": doc.id,
            "f": filename[:255],
            "h": digest,
            "b": (bank_label or "").strip()[:120] or None,
            "rr": rows_read,
            "k": len(kept),
            "s": skipped,
            "p": json.dumps(problems[:200]),
            "u": actor.user_id,
        },
    )
    for line in kept:
        db.execute(
            text(
                "INSERT INTO bank_statement_lines (id, org_id, statement_id, line_no, txn_date,"
                " amount_paise, reference, narration) VALUES (:id, :o, :s, :n, :d, :a, :r, :na)"
            ),
            {
                "id": uuid.uuid4(),
                "o": actor.org_id,
                "s": statement_id,
                "n": line["line_no"],
                "d": line["txn_date"],
                "a": line["amount_paise"],
                "r": line["reference"],
                "na": line["narration"],
            },
        )
    _audit(db, actor, "bank_statement_uploaded", statement_id, lines=len(kept), file=filename)
    result = auto_match(db, actor)
    return {**statement(db, statement_id), "matched_now": result["matched"]}


# -- matching --------------------------------------------------------------------------------


def _unmatched_payments(db: Session) -> list[Any]:
    return list(
        db.execute(
            text(
                "SELECT id, amount_paise, paid_on, utr FROM payables_payments"
                " WHERE status = 'released' AND bank_match = 'unmatched'"
            )
        )
    )


def _unmatched_lines(db: Session) -> list[Any]:
    return list(
        db.execute(
            text(
                "SELECT id, txn_date, amount_paise, reference, narration FROM"
                " bank_statement_lines WHERE status = 'unmatched' ORDER BY txn_date, line_no"
            )
        )
    )


def _link(
    db: Session, actor: Principal, line_id: uuid.UUID, payment_id: uuid.UUID, kind: str,
    note: str | None = None,
) -> None:  # fmt: skip
    try:
        with db.begin_nested():
            db.execute(
                text(
                    "UPDATE bank_statement_lines SET status = 'matched', payment_id = :p,"
                    " match_kind = :k, decided_by = :u, decided_at = now(), note = :n"
                    " WHERE id = :id AND status = 'unmatched'"
                ),
                {"p": payment_id, "k": kind, "u": actor.user_id, "n": note, "id": line_id},
            )
            db.execute(
                text(
                    "UPDATE payables_payments SET bank_match = 'matched', bank_match_kind = :k,"
                    " bank_line_id = :l, bank_matched_by = :u, bank_matched_at = now(),"
                    " bank_match_note = :n, updated_at = now() WHERE id = :p"
                ),
                {"k": kind, "l": line_id, "u": actor.user_id, "n": note, "p": payment_id},
            )
    except IntegrityError as exc:
        raise Conflict("this payment is already matched to another bank line") from exc
    _audit(db, actor, "payment_bank_matched", payment_id, line_id=line_id, kind=kind)


def auto_match(db: Session, actor: Principal) -> dict[str, int]:
    payments = _unmatched_payments(db)
    lines = _unmatched_lines(db)
    used_p: set[uuid.UUID] = set()
    used_l: set[uuid.UUID] = set()
    matched = 0
    # 1. By UTR and amount.
    for p in payments:
        if not p.utr:
            continue
        utr = _norm(p.utr)
        for line in lines:
            if line.id in used_l or line.amount_paise != p.amount_paise:
                continue
            if utr == _norm(line.reference) or (utr and utr in _norm(line.narration)):
                _link(db, actor, line.id, p.id, "utr")
                used_p.add(p.id)
                used_l.add(line.id)
                matched += 1
                break
    # 2. By amount and date, only when the pair is the only possible one on both sides.
    window = timedelta(days=DATE_WINDOW_DAYS)

    def close(p: Any, line: Any) -> bool:
        return bool(
            line.amount_paise == p.amount_paise and abs(line.txn_date - p.paid_on) <= window
        )

    open_p = [p for p in payments if p.id not in used_p and not p.utr]
    open_l = [line for line in lines if line.id not in used_l]
    for p in open_p:
        candidates = [line for line in open_l if line.id not in used_l and close(p, line)]
        if len(candidates) != 1:
            continue
        line = candidates[0]
        rivals = [q for q in open_p if q.id not in used_p and close(q, line)]
        if len(rivals) != 1:
            continue
        _link(db, actor, line.id, p.id, "amount_date")
        if line.reference:
            try:
                with db.begin_nested():
                    db.execute(
                        text(
                            "UPDATE payables_payments SET utr = :u WHERE id = :id AND utr IS NULL"
                        ),
                        {"u": line.reference[:40], "id": p.id},
                    )
            except IntegrityError:
                pass  # the reference is already some other payment's UTR; leave it
        used_p.add(p.id)
        used_l.add(line.id)
        matched += 1
    left = len([p for p in payments if p.id not in used_p])
    return {"matched": matched, "payments_still_unmatched": left}


def match_by_hand(
    db: Session, actor: Principal, line_id: uuid.UUID, payment_id: uuid.UUID, note: str | None
) -> dict[str, Any]:
    line = _line(db, line_id, lock=True)
    if line.status != "unmatched":
        raise Conflict(f"this bank line is already {line.status}")
    pay = db.execute(
        text(
            "SELECT id, amount_paise, status, bank_match FROM payables_payments"
            " WHERE id = :id FOR UPDATE"
        ),
        {"id": payment_id},
    ).first()
    if pay is None:
        raise NotAvailable()
    if pay.status != "released":
        raise Conflict("only a released payment can be matched with the bank")
    if pay.bank_match == "matched":
        raise Conflict("this payment is already matched")
    if pay.amount_paise != line.amount_paise and not (note or "").strip():
        raise InvalidPayment("the amounts differ; give a note explaining the match")
    _link(db, actor, line_id, payment_id, "manual", (note or "").strip()[:500] or None)
    return line_view(db, line_id)


def unmatch(db: Session, actor: Principal, line_id: uuid.UUID, reason: str) -> dict[str, Any]:
    if not (reason or "").strip():
        raise InvalidPayment("give the reason")
    line = _line(db, line_id, lock=True)
    if line.status == "unmatched":
        raise Conflict("this bank line is not matched or ignored")
    if line.payment_id:
        db.execute(
            text(
                "UPDATE payables_payments SET bank_match = 'unmatched', bank_match_kind = NULL,"
                " bank_line_id = NULL, bank_matched_by = NULL, bank_matched_at = NULL,"
                " bank_match_note = NULL, updated_at = now() WHERE id = :p"
            ),
            {"p": line.payment_id},
        )
    db.execute(
        text(
            "UPDATE bank_statement_lines SET status = 'unmatched', payment_id = NULL,"
            " match_kind = NULL, decided_by = :u, decided_at = now(), note = :n WHERE id = :id"
        ),
        {"u": actor.user_id, "n": reason.strip()[:500], "id": line_id},
    )
    _audit(db, actor, "bank_line_unmatched", line_id, payment_id=line.payment_id, reason=reason)
    return line_view(db, line_id)


def ignore(db: Session, actor: Principal, line_id: uuid.UUID, reason: str) -> dict[str, Any]:
    """A money-out line that is not a vendor payment (salary, tax, charges)."""
    if not (reason or "").strip():
        raise InvalidPayment("give the reason")
    line = _line(db, line_id, lock=True)
    if line.status != "unmatched":
        raise Conflict(f"this bank line is already {line.status}")
    db.execute(
        text(
            "UPDATE bank_statement_lines SET status = 'ignored', decided_by = :u,"
            " decided_at = now(), note = :n WHERE id = :id"
        ),
        {"u": actor.user_id, "n": reason.strip()[:500], "id": line_id},
    )
    _audit(db, actor, "bank_line_ignored", line_id, reason=reason)
    return line_view(db, line_id)


def mark_matched(db: Session, actor: Principal, payment_id: uuid.UUID, note: str) -> dict[str, Any]:
    """Confirmed with the bank another way (no statement line), with a note."""
    if not (note or "").strip():
        raise InvalidPayment("say how the payment was confirmed")
    pay = db.execute(
        text("SELECT status, bank_match FROM payables_payments WHERE id = :id FOR UPDATE"),
        {"id": payment_id},
    ).first()
    if pay is None:
        raise NotAvailable()
    if pay.status != "released":
        raise Conflict("only a released payment can be marked matched")
    if pay.bank_match == "matched":
        raise Conflict("this payment is already matched")
    db.execute(
        text(
            "UPDATE payables_payments SET bank_match = 'matched', bank_match_kind = 'marked',"
            " bank_matched_by = :u, bank_matched_at = now(), bank_match_note = :n,"
            " updated_at = now() WHERE id = :id"
        ),
        {"u": actor.user_id, "n": note.strip()[:500], "id": payment_id},
    )
    _audit(db, actor, "payment_marked_matched", payment_id, note=note)
    return {"payment_id": payment_id, "bank_match": "matched", "bank_match_kind": "marked"}


def unmark(db: Session, actor: Principal, payment_id: uuid.UUID, reason: str) -> dict[str, Any]:
    if not (reason or "").strip():
        raise InvalidPayment("give the reason")
    pay = db.execute(
        text("SELECT bank_match_kind FROM payables_payments WHERE id = :id FOR UPDATE"),
        {"id": payment_id},
    ).first()
    if pay is None:
        raise NotAvailable()
    if pay.bank_match_kind != "marked":
        raise Conflict("only a payment marked matched by hand can be unmarked here")
    db.execute(
        text(
            "UPDATE payables_payments SET bank_match = 'unmatched', bank_match_kind = NULL,"
            " bank_matched_by = NULL, bank_matched_at = NULL, bank_match_note = NULL,"
            " updated_at = now() WHERE id = :id"
        ),
        {"id": payment_id},
    )
    _audit(db, actor, "payment_unmarked", payment_id, reason=reason)
    return {"payment_id": payment_id, "bank_match": "unmatched"}


# -- reads -----------------------------------------------------------------------------------

LINE_COLUMNS = (
    "id, statement_id, line_no, txn_date, amount_paise, reference, narration, status,"
    " payment_id, match_kind, decided_by, decided_at, note"
)


def _line(db: Session, line_id: uuid.UUID, *, lock: bool = False) -> Any:
    row = db.execute(
        text(
            f"SELECT {LINE_COLUMNS} FROM bank_statement_lines WHERE id = :id"  # noqa: S608
            + (" FOR UPDATE" if lock else "")
        ),
        {"id": line_id},
    ).first()
    if row is None:
        raise NotAvailable()
    return row


def line_view(db: Session, line_id: uuid.UUID) -> dict[str, Any]:
    return dict(_line(db, line_id)._asdict())


def lines(
    db: Session, *, statement_id: uuid.UUID | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            f"SELECT {LINE_COLUMNS} FROM bank_statement_lines"  # noqa: S608
            " WHERE (CAST(:s AS uuid) IS NULL OR statement_id = :s)"
            " AND (CAST(:st AS text) IS NULL OR status = :st)"
            " ORDER BY txn_date, line_no LIMIT 2000"
        ),
        {"s": statement_id, "st": status},
    ).mappings()
    return [dict(r) for r in rows]


def statement(db: Session, statement_id: uuid.UUID) -> dict[str, Any]:
    row = (
        db.execute(
            text(
                "SELECT s.id, s.filename, s.bank_label, s.rows_read, s.lines_kept, s.skipped,"
                " s.problems, s.uploaded_by, s.uploaded_at,"
                " count(l.id) FILTER (WHERE l.status = 'matched') AS matched,"
                " count(l.id) FILTER (WHERE l.status = 'unmatched') AS unmatched,"
                " count(l.id) FILTER (WHERE l.status = 'ignored') AS ignored"
                " FROM bank_statements s LEFT JOIN bank_statement_lines l"
                " ON l.statement_id = s.id WHERE s.id = :id GROUP BY s.id"
            ),
            {"id": statement_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise NotAvailable()
    return dict(row)


def statements(db: Session) -> list[dict[str, Any]]:
    ids = db.scalars(
        text("SELECT id FROM bank_statements ORDER BY uploaded_at DESC LIMIT 200")
    ).all()
    return [statement(db, i) for i in ids]


def counts(db: Session, project_id: uuid.UUID | None = None) -> dict[str, int]:
    row = db.execute(
        text(
            "SELECT count(*) FILTER (WHERE status = 'released' AND bank_match = 'matched')"
            " AS matched, count(*) FILTER (WHERE status = 'released'"
            " AND bank_match = 'unmatched') AS unmatched FROM payables_payments"
            " WHERE CAST(:p AS uuid) IS NULL OR project_id = :p"
        ),
        {"p": project_id},
    ).one()
    lines_left = int(
        db.scalar(text("SELECT count(*) FROM bank_statement_lines WHERE status = 'unmatched'")) or 0
    )
    return {
        "payments_matched_with_bank": int(row.matched),
        "payments_not_matched_yet": int(row.unmatched),
        "bank_lines_unmatched": lines_left,
    }
