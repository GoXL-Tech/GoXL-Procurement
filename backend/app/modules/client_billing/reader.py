"""Reading a bill the company prepared itself: find the heading, the columns that matter and
the BOQ line each row is about. Plain rules, no guessing beyond them: a row that fits no BOQ
line says so, and a person picks one.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core.errors import Conflict
from app.core.money import to_paise
from app.core.sheets import InvalidSheet, read_workbook

__all__ = ["check", "match", "read"]

HUNDRED = Decimal(100)
THREE = Decimal("0.001")
MAX_ROWS = 5000
_NUMBER = re.compile(r"^-?\d+(\.\d+)?([eE][+-]?\d+)?$")
_SECOND = re.compile(r"this|current|present|previous|up ?to|cumulative")
_DESCRIPTION = re.compile(r"desc|particular|item of work|name of (work|item)")
_NOT_THIS = re.compile(
    r"boq|contract|tender|wo qty|order qty|previous|balance|up ?to|cumulative|total to date"
)
_THIS = r"(this|current|present)"
_QTY = r"(qty|quantity)"
_TO_DATE = r"(up ?to|cumulative|total to date)"
_AMOUNT = r"(amount|value)"
_TOTAL = re.compile(
    r"^(sub ?total|total|grand total|gst|cgst|sgst|igst|retention|net payable|less\b)", re.I
)


def _clean(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def _number(value: str) -> Decimal | None:
    words = re.sub(r"[,₹\s]|rs\.?", "", value or "", flags=re.I)
    if not _NUMBER.match(words):
        return None
    try:
        found = Decimal(words)
    except InvalidOperation:
        return None
    return found if abs(found) < Decimal(10) ** 11 else None


def _find(heads: list[str], yes: str, no: re.Pattern[str] | None = None) -> int:
    for at, head in enumerate(heads):
        if re.search(yes, head) and not (no and no.search(head)):
            return at
    return -1


def _heads(rows: list[list[str]], at: int) -> tuple[list[str], bool]:
    head = [_clean(v).lower() for v in rows[at]]
    under = [_clean(v).lower() for v in rows[at + 1]] if at + 1 < len(rows) else []
    # A second heading row often carries "this bill / previous / up to date".
    two = any(_SECOND.search(v) for v in under) and all(_number(v) is None for v in under)
    if not two:
        return head, False
    full, last = [], ""
    for i in range(max(len(head), len(under))):
        top = head[i] if i < len(head) else ""
        last = top or last
        low = under[i] if i < len(under) else ""
        full.append(f"{last} {low}" if low else top)
    return full, True


def _sheet(rows: list[list[str]]) -> list[dict[str, Any]]:
    for at in range(min(len(rows), 40)):
        heads, two = _heads(rows, at)
        words = _find(heads, _DESCRIPTION.pattern)
        if words < 0:
            continue
        now = _find(heads, rf"{_THIS}.*{_QTY}|{_QTY}.*{_THIS}")
        total = _find(heads, rf"{_TO_DATE}.*{_QTY}|{_QTY}.*(up ?to|cumulative|to date)")
        if now < 0:
            now = _find(heads, _QTY, _NOT_THIS)
        if now < 0 and total < 0:
            continue
        rate = _find(heads, "rate", re.compile(_AMOUNT))
        amount = _find(heads, rf"{_THIS}.*{_AMOUNT}|{_AMOUNT}.*{_THIS}")
        if amount < 0:
            amount = _find(heads, _AMOUNT, _NOT_THIS)
        code = _find(heads, r"^(s\.? ?no|sr\.? ?no|sl\.? ?no|item no|item code|code|no\.?)(\b|$)")
        unit = _find(heads, r"^unit|uom")
        found = _rows(rows, at + (2 if two else 1), (code, words, unit, now, total, rate, amount))
        if found:
            return found
    return []


def _rows(
    rows: list[list[str]], start: int, columns: tuple[int, int, int, int, int, int, int]
) -> list[dict[str, Any]]:
    code, words, unit, now, total, rate, amount = columns
    out = []
    for n, row in enumerate(rows[start:], start=start + 1):

        def cell(at: int, row: list[str] = row) -> str:
            return _clean(row[at]) if 0 <= at < len(row) else ""

        said = cell(words)
        if not said or _TOTAL.match(said):
            continue
        quantity, to_date = _number(cell(now)), _number(cell(total))
        quantity = quantity if quantity and quantity > 0 else None
        to_date = to_date if to_date and to_date > 0 else None
        if quantity is None and to_date is None:
            continue
        worth = _number(cell(amount))
        worth = worth if worth and worth > 0 else None
        each = _number(cell(rate))
        if not each or each <= 0:
            each = worth / quantity if worth and quantity else Decimal(0)
        out.append(
            {
                "row": n,
                "code": cell(code)[:60],
                "description": said[:2000],
                "unit": cell(unit)[:24],
                "quantity": quantity.quantize(THREE) if quantity else None,
                "to_date": to_date.quantize(THREE) if to_date else None,
                "rate_paise": to_paise(each * HUNDRED),
                "amount_paise": to_paise(worth * HUNDRED) if worth else None,
            }
        )
    return out


def read(data: bytes, filename: str) -> list[dict[str, Any]] | None:
    """The bill's lines, or None for a PDF, which is kept and its value typed by a person."""
    if data.startswith(b"%PDF-"):
        return None
    if data[:4] == b"\xd0\xcf\x11\xe0":
        raise Conflict("this is an old Excel file (.xls); save it as .xlsx and upload it")
    try:
        sheets = read_workbook(data)
    except InvalidSheet as exc:
        raise Conflict(f"{filename}: {exc}") from exc
    best: list[dict[str, Any]] = []
    for _name, rows in sheets:
        found = _sheet(rows)
        best = found if len(found) > len(best) else best
    if not best:
        raise Conflict(
            "no bill lines were found; use headings for description, quantity and rate, or"
            " download the Excel format"
        )
    if len(best) > MAX_ROWS:
        raise Conflict(f"at most {MAX_ROWS} lines in one bill")
    return best


# -- which BOQ line a row is about ------------------------------------------------------------


def _words(text: str) -> set[str]:
    return {w for w in re.split(r"[^a-z0-9]+", text.lower()) if len(w) > 2}


def _key(code: str) -> str:
    return re.sub(r"\.0$", "", re.sub(r"[^a-z0-9.]", "", code.lower()))


def match(rows: list[dict[str, Any]], lines: list[dict[str, Any]]) -> None:
    """Give each row the `line_id` whose words fit it best, or None."""
    known = [
        (line, _words(f"{line['name']} {line['parent']}"), _key(line["code"])) for line in lines
    ]
    for row in rows:
        mine, key = _words(row["description"]), _key(row["code"])
        best, score = None, 0.0
        for line, theirs, code in known:
            fits = 0.45 if key and key == code else 0.0
            if mine and theirs:
                least, most = sorted((len(mine), len(theirs)))
                fits += len(mine & theirs) / least * (0.7 + 0.3 * least / most)
            if fits > score:
                best, score = line, fits
        row["line_id"] = str(best["id"]) if best and score >= 0.6 else None


def check(
    rows: list[dict[str, Any]], lines: dict[str, dict[str, Any]], billed: dict[str, Decimal]
) -> None:
    """What this bill adds on each row, and what somebody should look at before it is sent."""
    here: dict[str, Decimal] = {}
    for row in rows:
        line = lines.get(row["line_id"] or "")
        before = billed.get(row["line_id"] or "", Decimal(0)) if line else Decimal(0)
        notes = []
        if row["quantity"] is not None:
            now = row["quantity"]
        else:
            now = max(Decimal(0), row["to_date"] - before - here.get(row["line_id"] or "", 0))
        row["this_bill"] = now
        worth = to_paise(now * row["rate_paise"])
        row["value_paise"] = row["amount_paise"] if row["amount_paise"] is not None else worth
        if line is None:
            notes.append("Not in the BOQ: an extra item")
        else:
            total = before + here.get(row["line_id"], Decimal(0)) + now
            here[row["line_id"]] = here.get(row["line_id"], Decimal(0)) + now
            if total > line["quantity"] * Decimal("1.0005"):
                notes.append(f"Total {total.normalize():f} is more than the BOQ")
            rate = Decimal(line["rate_paise"])
            if rate and row["rate_paise"] and abs(row["rate_paise"] - rate) > rate / 200:
                notes.append("Rate differs from the BOQ")
        if row["rate_paise"] <= 0:
            notes.append("No rate")
        elif row["amount_paise"] is not None:
            slack = max(200, int(row["amount_paise"] * 0.002))
            if abs(worth - row["amount_paise"]) > slack:
                notes.append("Amount is not quantity x rate")
        row["checks"] = notes
