"""Reading the GSTR-2B JSON file downloaded from the GST portal.

The layout is the GST Network's own, as its API returns it (also published by GST service
providers): the statement holds the buyer's `gstin`, the month as `rtnprd` (MMYYYY) and the
documents in `docdata`, inside one or more `data` envelopes. Supplier invoices are
`docdata.b2b[]` (`ctin`, the supplier) -> `inv[]` (`inum`, `dt`, `txval`, `igst`, `cgst`,
`sgst`). Older files carry the amounts per tax rate in `inv[].items[]`; they are added up.

Only these invoices are returned, as rows with the column names `gst.upload_gstr2b` already
reads from a sheet, so matching is the same whatever the file. Everything else in the file
(amendments, credit notes, imports, ...) is counted and reported, never guessed at.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

from app.core.sheets import MAX_ROWS

ENVELOPES = 4  # `data` inside `data`, as the portal and the API wrap it
MAX_RUPEES = Decimal(10) ** 13  # keeps an absurd number out of the sums and the database
AMOUNTS = {"txval": "txval", "igst": "iamt", "cgst": "camt", "sgst": "samt"}
SECTIONS = {
    "b2ba": "amended invoices",
    "cdnr": "credit and debit notes",
    "cdnra": "amended credit and debit notes",
    "isd": "input service distributor credits",
    "isda": "amended input service distributor credits",
    "impg": "imports of goods",
    "impga": "amended imports of goods",
    "impgsez": "imports from SEZ units",
    "impgseza": "amended imports from SEZ units",
    "ecom": "e-commerce operator documents",
    "ecoma": "amended e-commerce operator documents",
}


class InvalidGstr2b(ValueError):
    """The file is not a GSTR-2B JSON file that can be read."""


def looks_like_json(data: bytes) -> bool:
    """Decided by what the file is, not by its name, like the sheets."""
    return data.removeprefix(b"\xef\xbb\xbf").lstrip()[:1] in (b"{", b"[")


def _not_a_number(value: str) -> Any:
    raise ValueError(value)


def _load(data: bytes) -> Any:
    try:
        return json.loads(
            data.decode("utf-8-sig"), parse_float=Decimal, parse_constant=_not_a_number
        )
    except (ValueError, RecursionError) as exc:  # covers bad UTF-8 and bad JSON
        raise InvalidGstr2b("the JSON file is damaged or incomplete; download it again") from exc


def _statement(content: Any) -> dict[str, Any]:
    for _ in range(ENVELOPES + 1):
        if not isinstance(content, dict):
            break
        if isinstance(content.get("docdata"), dict):
            return content
        content = content.get("data")
    raise InvalidGstr2b("this JSON file is not a GSTR-2B from the GST portal")


def _period(value: Any) -> str | None:
    match = re.fullmatch(r"(0[1-9]|1[0-2])(20\d\d)", value) if isinstance(value, str) else None
    return f"{match[2]}-{match[1]}" if match else None


def _text(value: Any) -> str:
    """A name or number as text; "" for anything that cannot be one."""
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    return value.strip() if isinstance(value, str) and value.isprintable() else ""


def _amount(holder: dict[str, Any], name: str) -> Decimal:
    value = holder.get(name)
    if value is None or value == "":
        return Decimal(0)
    if isinstance(value, bool) or not isinstance(value, int | Decimal):
        raise ValueError(f"{name} is not a number")
    if value < 0:
        raise ValueError(f"{name} is below zero")
    if value > MAX_RUPEES:
        raise ValueError(f"{name} is too large")
    return Decimal(value)


def _row(ctin: str, inv: dict[str, Any]) -> dict[str, str]:
    row = {"ctin": ctin, "inum": _text(inv.get("inum")), "idt": _text(inv.get("dt"))}
    holders: list[Any] = [inv]
    if not any(name in inv for name in AMOUNTS):
        items = inv.get("items")
        holders = items if isinstance(items, list) else []
    if not holders or not all(isinstance(h, dict) for h in holders):
        raise ValueError("has no amounts")
    if not any(name in h for h in holders for name in AMOUNTS if name != "txval"):
        raise ValueError("has no tax amounts")
    for name, column in AMOUNTS.items():
        row[column] = f"{sum((_amount(h, name) for h in holders), Decimal(0)):f}"
    return row


def _invoices(b2b: Any) -> Iterator[tuple[str, Any]]:
    for supplier in b2b if isinstance(b2b, list) else []:
        supplier = supplier if isinstance(supplier, dict) else {}
        found = supplier.get("inv")
        for inv in found if isinstance(found, list) else [None]:
            yield _text(supplier.get("ctin")), inv


def read_gstr2b_json(data: bytes) -> tuple[list[tuple[str, dict[str, str]]], str | None, list[str]]:
    """(invoices, each with a name for messages; the month, like 2026-11; what was not read)."""
    statement = _statement(_load(data))
    docs = statement["docdata"]
    rows: list[tuple[str, dict[str, str]]] = []
    problems: list[str] = []
    seen = 0
    for ctin, inv in _invoices(docs.get("b2b")):
        seen += 1
        if seen > MAX_ROWS:
            raise InvalidGstr2b(f"at most {MAX_ROWS} invoices in one file")
        number = _text(inv.get("inum")) if isinstance(inv, dict) else ""
        name = f"invoice {number[:40]}" if number else f"invoice no. {seen} in the file"
        try:
            if not isinstance(inv, dict):
                raise ValueError("cannot be read")
            rows.append((name, _row(ctin, inv)))
        except ValueError as exc:
            problems.append(f"{name}: {exc}")
    if not seen:
        raise InvalidGstr2b("the file has no supplier invoices (B2B) to match")
    for key, entries in docs.items():
        if key != "b2b" and isinstance(entries, list) and entries:
            what = SECTIONS.get(key, "another section")
            problems.append(f"Not read: {what} ({_text(key)[:20]}). Only B2B invoices are matched.")
    return rows, _period(statement.get("rtnprd")), problems
