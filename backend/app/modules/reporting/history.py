"""Previous years' purchases: importing them, and the lines every analysis reads.

Prototype "Import data" tab (Super Admin only, role-screen-access.md "Import past data"):
Excel / CSV with the columns Date, Description, Category (optional), Qty, UoM, Rate,
Amount (optional), Vendor, Project — or rows pasted as "date, description, uom, qty, rate,
vendor, project". A preview first; unreadable rows are listed with their line and left out,
the readable ones are imported on confirm, as the prototype does. A missing category is
guessed from the description with the prototype's keyword list and marked as guessed.

The analysis also reads live purchases from the suite through `register_purchase_source`
(purchase orders, when they exist); this module never reads another module's tables.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.principal import Principal
from app.core.sheets import InvalidSheet, read_table
from app.platform.audit.public import record
from app.platform.documents.public import InvalidDocument, store

MODULE = "reporting"
CAPABILITY = "reporting.insights"
IST = ZoneInfo("Asia/Kolkata")
MAX_PASTED_LINES = 2000
EXCEL_EPOCH = date(1899, 12, 30)
DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%b-%Y", "%d %b %Y", "%d-%b-%y")

DATE_COLS = ("date", "po_date", "order_date", "invoice_date", "purchase_date")
DESC_COLS = ("description", "material", "item", "material_description", "particulars")
QTY_COLS = ("qty", "quantity")
RATE_COLS = ("rate", "price", "unit_rate", "unit_price")
CAT_COLS = ("category", "cat", "group")
UOM_COLS = ("uom", "unit")
AMOUNT_COLS = ("amount", "value", "total")
VENDOR_COLS = ("vendor", "supplier", "vendor_name")
PROJECT_COLS = ("project", "project_code", "site")
TEMPLATE = (
    "Date,Description,Category,Qty,UoM,Rate,Amount,Vendor,Project\n"
    "2025-03-12,OPC 53 cement,Cement,5000,Bag,372,1860000,Western India Cement Dealers,EPC-014\n"
)

# The prototype's keyword list, in its order; the first match wins.
KEYWORDS: tuple[tuple[str, str], ...] = (
    (r"cement", "Cement"),
    (r"tmt|rebar|reinforc", "Reinforcement Steel"),
    (r"steel|plate|girder|section", "Structural Steel"),
    (r"cable|conductor|wire", "Cables & Conductors"),
    (r"copper|alumin", "Aluminium & Copper"),
    (r"pipe|fitting", "Piping & Fittings"),
    (r"valve", "Valves"),
    (r"pump", "Pumps"),
    (r"transformer|switchgear|panel|mcc", "Transformers & Switchgear"),
    (r"motor|drive|vfd|servo", "Motors & Drives"),
    (r"bearing|gearbox", "Bearings & Power Transmission"),
    (r"hydraulic|pneumatic|cylinder", "Hydraulics & Pneumatics"),
    (r"plc|automation|instrument", "Automation & Controls"),
    (r"diesel|hsd|fuel|lubric|oil", "Fuel & Lubricants"),
)
FALLBACK_CATEGORY = "Tools & Consumables"


class InvalidImport(ValueError):
    """The file cannot be imported at all (no readable column names, nothing valid)."""


@dataclass(frozen=True)
class PurchaseLine:
    """One purchase as the analysis sees it, imported or live."""

    purchase_date: date
    category: str
    description: str
    uom: str
    qty: Decimal
    rate_paise: int
    amount_paise: int
    vendor: str | None
    project: str | None
    source: str  # "imported" or the module that offered it


PurchaseSource = Callable[[Session], Iterable[PurchaseLine]]
_SOURCES: dict[str, PurchaseSource] = {}


def register_purchase_source(module: str, source: PurchaseSource) -> None:
    """A module that records purchases (purchase orders) offers them to the analysis."""
    _SOURCES[module] = source


def unregister_purchase_source(module: str) -> None:
    _SOURCES.pop(module, None)


def today() -> date:
    return datetime.now(IST).date()


def guess_category(description: str) -> str:
    for pattern, category in KEYWORDS:
        if re.search(pattern, description, re.IGNORECASE):
            return category
    return FALLBACK_CATEGORY


def _pick(row: dict[str, str], names: tuple[str, ...]) -> str:
    for name in names:
        value = row.get(name, "").strip()
        if value:
            return value
    return ""


def _date(value: str) -> date:
    v = value.strip()
    if re.fullmatch(r"\d{4,5}(\.0+)?", v):  # an Excel day number
        return EXCEL_EPOCH + timedelta(days=int(float(v)))
    v = v.split(" ")[0] if re.match(r"\d{4}-\d{2}-\d{2}[ T]", v) else v.split("T")[0]
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"unreadable date {value!r}")


def _number(value: str, what: str) -> Decimal:
    v = value.replace(",", "").replace("₹", "").replace("INR", "").replace("Rs.", "").strip()
    try:
        number = Decimal(v)
    except InvalidOperation as exc:
        raise ValueError(f"unreadable {what} {value!r}") from exc
    if not number.is_finite() or number <= 0:
        raise ValueError(f"{what} must be more than zero")
    return number


def _line(n: int, row: dict[str, str], on: date) -> dict[str, Any]:
    raw_date, desc = _pick(row, DATE_COLS), _pick(row, DESC_COLS)
    if not raw_date or not desc:
        raise ValueError("needs a date and a description")
    when = _date(raw_date)
    if when > on:
        raise ValueError("the date is in the future")
    qty = _number(_pick(row, QTY_COLS), "quantity").quantize(Decimal("0.001"))
    rate = int((_number(_pick(row, RATE_COLS), "rate") * 100).to_integral_value())
    raw_amount = _pick(row, AMOUNT_COLS)
    amount = (
        int((_number(raw_amount, "amount") * 100).to_integral_value())
        if raw_amount
        else int((qty * rate).to_integral_value())
    )
    if qty <= 0 or rate <= 0 or amount <= 0:
        raise ValueError("quantity, rate and amount must be more than zero")
    category = _pick(row, CAT_COLS)[:100]
    return {
        "line_no": n,
        "purchase_date": when,
        "category": category or guess_category(desc),
        "category_guessed": not category,
        "description": desc[:300],
        "uom": (_pick(row, UOM_COLS) or "Nos")[:16],
        "qty": qty,
        "rate_paise": rate,
        "amount_paise": amount,
        "vendor_name": _pick(row, VENDOR_COLS)[:200] or None,
        "project_code": _pick(row, PROJECT_COLS)[:60] or None,
    }


def _pasted_table(pasted: str) -> list[dict[str, str]]:
    """'date, description, uom, qty, rate, vendor, project' per line, comma or tab."""
    lines = [ln for ln in pasted.splitlines() if ln.strip()]
    if len(lines) > MAX_PASTED_LINES:
        raise InvalidImport(f"at most {MAX_PASTED_LINES} pasted lines")
    names = ("date", "description", "uom", "qty", "rate", "vendor", "project")
    table = []
    for ln in lines:
        cells = next(csv.reader(io.StringIO(ln), delimiter="\t" if "\t" in ln else ","))
        table.append({k: (cells[i].strip() if i < len(cells) else "") for i, k in enumerate(names)})
    return table


def _read(
    *, filename: str | None, data: bytes | None, pasted: str | None
) -> tuple[list[dict[str, Any]], list[str], int]:
    if data is not None and filename:
        try:
            table = read_table(data, filename)
        except InvalidSheet as exc:
            raise InvalidImport(str(exc)) from exc
        header = set(table[0])
        if not any(c in header for c in DATE_COLS) or not any(c in header for c in DESC_COLS):
            raise InvalidImport(
                "the file needs at least the Date, Description, Qty and Rate columns"
            )
        first = 2  # line 1 names the columns
    elif pasted and pasted.strip():
        table, first = _pasted_table(pasted), 1
    else:
        raise InvalidImport("upload a file or paste rows")
    on, lines, skipped = today(), [], []
    for n, row in enumerate(table, start=first):
        try:
            lines.append(_line(n, row, on))
        except ValueError as exc:
            skipped.append(f"line {n}: {exc}")
    return lines, skipped, len(table)


def _preview_view(lines: list[dict[str, Any]], skipped: list[str], read: int) -> dict[str, Any]:
    return {
        "rows_read": read,
        "valid_lines": len(lines),
        "skipped": skipped[:200],
        "skipped_count": len(skipped),
        "total_paise": sum(x["amount_paise"] for x in lines),
        "guessed_categories": sum(1 for x in lines if x["category_guessed"]),
        "preview": [_line_view(x) for x in lines[:6]],
    }


def _line_view(x: dict[str, Any]) -> dict[str, Any]:
    return {**x, "qty": str(x["qty"])}


def import_history(
    db: Session,
    actor: Principal,
    *,
    filename: str | None = None,
    data: bytes | None = None,
    pasted: str | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Preview (nothing saved) or import. The same file or pasted text cannot be imported
    twice; a wrong import is taken out with `remove_import`."""
    lines, skipped, read = _read(filename=filename, data=data, pasted=pasted)
    result = {**_preview_view(lines, skipped, read), "saved": False}
    if not confirm:
        return result
    if not lines:
        raise InvalidImport("no valid lines to import - check the Date, Description, Qty and Rate")
    raw = data if data is not None else (pasted or "").encode()
    digest = hashlib.sha256(raw).digest()
    if db.scalar(
        text("SELECT EXISTS (SELECT 1 FROM reporting_import_batches WHERE sha256 = :h)"),
        {"h": digest},
    ):
        raise Conflict("this data has already been imported")
    document_id = None
    if data is not None and filename:
        try:
            document_id = store(
                db,
                org_id=actor.org_id,
                owner_module=MODULE,
                purpose="purchase_history",
                filename=filename,
                data=data,
                subject=None,
                uploaded_by=actor.user_id,
            ).id
        except InvalidDocument as exc:
            raise InvalidImport(str(exc)) from exc
    batch_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO reporting_import_batches (id, org_id, document_id, sha256, filename,"
            " lines, skipped, imported_by) VALUES (:id, :o, :d, :h, :f, :n,"
            " CAST(:s AS jsonb), :u)"
        ),
        {
            "id": batch_id,
            "o": actor.org_id,
            "d": document_id,
            "h": digest,
            "f": (filename or "pasted rows")[:255],
            "n": len(lines),
            "s": json.dumps(skipped[:200]),
            "u": actor.user_id,
        },
    )
    for x in lines:
        db.execute(
            text(
                "INSERT INTO reporting_purchase_history (id, org_id, batch_id, line_no,"
                " purchase_date, category, category_guessed, description, uom, qty, rate_paise,"
                " amount_paise, vendor_name, project_code) VALUES (:id, :o, :b, :line_no,"
                " :purchase_date, :category, :category_guessed, :description, :uom, :qty,"
                " :rate_paise, :amount_paise, :vendor_name, :project_code)"
            ),
            {**x, "id": uuid.uuid4(), "o": actor.org_id, "b": batch_id},
        )
    record(
        db,
        org_id=actor.org_id,
        action="reporting.history_imported",
        actor_user_id=actor.user_id,
        subject_type="purchase_history_import",
        subject_id=str(batch_id),
        data={"lines": len(lines), "skipped": len(skipped), "filename": filename},
    )
    return {**result, "saved": True, "batch_id": batch_id}


def remove_import(db: Session, actor: Principal, batch_id: uuid.UUID, reason: str) -> None:
    """Take a wrong import out of every analysis. The lines stay on record."""
    if not (reason or "").strip():
        raise InvalidImport("give the reason")
    if not db.scalar(
        text("SELECT EXISTS (SELECT 1 FROM reporting_import_batches WHERE id = :b)"),
        {"b": batch_id},
    ):
        raise NotAvailable()
    done = db.execute(
        text(
            "INSERT INTO reporting_import_removals (batch_id, org_id, reason, removed_by)"
            " VALUES (:b, :o, :r, :u) ON CONFLICT DO NOTHING"
        ),
        {"b": batch_id, "o": actor.org_id, "r": reason.strip()[:500], "u": actor.user_id},
    )
    if not getattr(done, "rowcount", 0):
        raise Conflict("this import has already been removed")
    record(
        db,
        org_id=actor.org_id,
        action="reporting.history_import_removed",
        actor_user_id=actor.user_id,
        subject_type="purchase_history_import",
        subject_id=str(batch_id),
        data={"reason": reason.strip()},
    )


def imports(db: Session) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT b.id, b.filename, b.lines, b.skipped, b.imported_by, b.imported_at,"
            " r.reason AS removed_reason, r.removed_at, r.removed_by"
            " FROM reporting_import_batches b"
            " LEFT JOIN reporting_import_removals r ON r.batch_id = b.id"
            " ORDER BY b.imported_at DESC"
        )
    ).mappings()
    return [{**dict(r), "removed": r["removed_at"] is not None} for r in rows]


def imported_lines(
    db: Session, *, limit: int = 15, project: str | None = None
) -> list[dict[str, Any]]:
    """The latest imported lines (the prototype's "Imported lines" table)."""
    rows = db.execute(
        text(
            "SELECT h.purchase_date, h.description, h.category, h.category_guessed, h.qty,"
            " h.uom, h.rate_paise, h.amount_paise, h.vendor_name, h.project_code, h.batch_id"
            " FROM reporting_purchase_history h"
            " WHERE NOT EXISTS (SELECT 1 FROM reporting_import_removals r"
            " WHERE r.batch_id = h.batch_id)"
            " AND (CAST(:code AS text) IS NULL OR h.project_code = :code)"
            " ORDER BY h.purchase_date DESC, h.line_no DESC LIMIT :n"
        ),
        {"n": max(1, min(limit, 200)), "code": project},
    ).mappings()
    return [{**dict(r), "qty": str(r["qty"])} for r in rows]


def all_lines(db: Session) -> list[PurchaseLine]:
    """Every purchase the analysis counts: imported lines still in force, plus what the
    suite's own modules offer."""
    rows = db.execute(
        text(
            "SELECT purchase_date, category, description, uom, qty, rate_paise, amount_paise,"
            " vendor_name, project_code FROM reporting_purchase_history h"
            " WHERE NOT EXISTS (SELECT 1 FROM reporting_import_removals r"
            " WHERE r.batch_id = h.batch_id)"
        )
    ).all()
    out = [
        PurchaseLine(
            r.purchase_date,
            r.category,
            r.description,
            r.uom,
            Decimal(r.qty),
            int(r.rate_paise),
            int(r.amount_paise),
            r.vendor_name,
            r.project_code,
            "imported",
        )
        for r in rows
    ]
    for source in list(_SOURCES.values()):
        out.extend(source(db))
    return out
