"""Reading a bill of quantities: a sheet, or lines pasted into the screen.

The founder's step 2 takes an Excel or CSV with **Description, UoM, Quantity, Rate**, and
optionally Category and Item Code (JM p.15). The same columns are accepted from a paste,
which is the other way the screen offers.

All or nothing, as everywhere else: every row is checked before anything is written, and
one bad row refuses the whole import naming the row and what is wrong with it.

The **setup workbook** of step 1 - one file carrying Project, BOQ and Departments sheets -
is not read here. Only the BOQ sheet's columns are documented; the other two are an open
gap (BRG-P4), and guessing a company's column names would be worse than asking.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from app.core import sheets
from app.core.errors import Conflict

COLUMNS = {
    "description": "description",
    "uom": "uom",
    "unit": "uom",
    "quantity": "quantity",
    "qty": "quantity",
    "rate": "rate",
    "category": "category",
    "item_code": "item_code",
    "itemcode": "item_code",
    "code": "item_code",
    "department": "department",
    "type": "line_type",
}
REQUIRED = ("description", "uom", "quantity", "rate")


def _rate_to_paise(value: str) -> int:
    """A rate is typed in rupees on this screen, and stored in paise."""
    try:
        rupees = Decimal(value.replace(",", "").strip())
    except InvalidOperation as exc:
        raise ValueError("rate is not a number") from exc
    if rupees < 0:
        raise ValueError("rate cannot be negative")
    from app.core.money import to_paise

    return to_paise(rupees * 100)


def _row(raw: dict[str, str], *, number: int) -> dict[str, Any]:
    row = {COLUMNS[k]: v for k, v in raw.items() if k in COLUMNS}
    missing = [c for c in REQUIRED if not (row.get(c) or "").strip()]
    if missing:
        raise ValueError(f"missing {', '.join(missing)}")
    try:
        quantity = Decimal(str(row["quantity"]).replace(",", "").strip())
    except InvalidOperation as exc:
        raise ValueError("quantity is not a number") from exc
    if quantity <= 0:
        raise ValueError("quantity must be more than zero")
    line_type = (row.get("line_type") or "").strip().lower() or None
    if line_type in ("m", "mat"):
        line_type = "material"
    if line_type in ("s", "svc", "work", "works"):
        line_type = "service"
    if line_type not in (None, "material", "service"):
        raise ValueError("type must be material or service")
    return {
        "description": row["description"].strip(),
        "uom": row["uom"].strip(),
        "quantity": quantity,
        "tender_rate_paise": _rate_to_paise(row["rate"]),
        "category": (row.get("category") or "").strip() or None,
        "item_code": (row.get("item_code") or "").strip() or None,
        "department": (row.get("department") or "").strip() or None,
        "line_type": line_type,
    }


def _parse(table: list[dict[str, str]]) -> list[dict[str, Any]]:
    if not table:
        raise Conflict("the BOQ has no rows")
    unknown = sorted(set(table[0]) - set(COLUMNS))
    if unknown:
        raise Conflict(f"columns this BOQ should not have: {', '.join(unknown)}")
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    for number, raw in enumerate(table, start=2):  # row 1 is the header
        try:
            rows.append(_row(raw, number=number))
        except ValueError as exc:
            errors.append(f"row {number}: {exc}")
    if errors:
        raise Conflict("the BOQ was refused and nothing was imported: " + "; ".join(errors[:20]))
    return rows


def from_sheet(data: bytes, filename: str) -> list[dict[str, Any]]:
    try:
        table = sheets.read_table(data, filename)
    except sheets.InvalidSheet as exc:
        raise Conflict(str(exc)) from exc
    return _parse(table)


def from_paste(text_block: str) -> list[dict[str, Any]]:
    """The screen's "paste BOQ lines". The paste is read as CSV, header row included."""
    return from_sheet(text_block.encode(), "pasted.csv")


def template() -> dict[str, Any]:
    return {
        "columns": ["description", "uom", "quantity", "rate"],
        "optional": ["category", "item_code", "department", "type"],
        "notes": {
            "rate": "in rupees, as the screen shows it; stored as paise",
            "type": "material or service; read from the description when left out",
            "quantity": "the BOQ quantity; the quantity formulator on step 3 can replace it",
        },
        "example": "description,uom,quantity,rate\nOPC 53 cement,bag,4000,410.50\n",
    }
