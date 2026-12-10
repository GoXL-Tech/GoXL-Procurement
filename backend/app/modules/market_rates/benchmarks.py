"""Vendor quotes against the benchmark, and one material's rates side by side.

The prototype's two lower panels on the "market" screen: "Vendor quotes vs market
benchmark" (one row per material) and "Source comparison" (one material's previous
purchase, supplier average, benchmark, tender, CAPEX and best quote).

**Which benchmark.** The prototype uses a rupee commodity price for a material linked to
a commodity, and falls back to the material's "internal standard rate (no external
index)". This suite's official source is a price *index*; founder decision MR-1 (10 Dec
2026) turns it into rupees: a material the company has linked to an index item gets the
Material Master rate moved by the index since the link's starting month (`links.py`).
That rupee rate is the benchmark ("vs market") and the "External benchmark" bar, with the
index item's 12-month movement. A material not linked keeps the Material Master benchmark
(BRG-M8), and its external benchmark and movement stay None - never guessed.

**Where the figures come from.** They belong to other modules (Material Master, Purchase
Orders, Quotations), and this module depends on none of them. The composition root
(`app.main.wire_market_rates`) registers one reader per figure; a reader returns None
when its module is not licensed for the company, and the screen then names the figure
as not available instead of showing a zero.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import NotAvailable
from app.core.principal import Principal

READERS = ("lines", "purchases", "quotes")
Reader = Callable[[Session, Principal], Any]
_READERS: dict[str, Reader] = {}

# The prototype's colours on "vs market": above 3 % is red with a warning sign, above 0 is
# amber, at or below the benchmark is green.
ABOVE_BP = 300

EXTERNAL = (
    "external_benchmark: no material is linked to the official index yet"
    " (PUT /market-rates/links/{item_id})"
)


def register(name: str, reader: Reader) -> None:
    if name not in READERS:
        raise ValueError(f"unknown reader {name!r}")
    _READERS[name] = reader


def unregister(name: str) -> None:
    _READERS.pop(name, None)


def _read(name: str, db: Session, actor: Principal) -> Any:
    reader = _READERS.get(name)
    return None if reader is None else reader(db, actor)


def _bp(value: int, against: int) -> int:
    return int(
        (Decimal(value - against) * 10000 / Decimal(against)).quantize(Decimal(1), ROUND_HALF_UP)
    )


def _status(bp: int) -> str:
    if bp > ABOVE_BP:
        return "above_market"
    return "slightly_above" if bp > 0 else "at_or_below"


def _average(history: list[dict[str, Any]]) -> int | None:
    if not history:
        return None
    total = sum((Decimal(h["unit_rate_paise"]) for h in history), Decimal(0))
    return int((total / len(history)).quantize(Decimal(1), ROUND_HALF_UP))


def _figures(db: Session, actor: Principal) -> tuple[Any, Any, Any, Any, list[str]]:
    from app.modules.market_rates import links

    lines = _read("lines", db, actor)
    purchases = _read("purchases", db, actor)
    quotes = _read("quotes", db, actor)
    linked = links.links(db)
    points = links._points(db) if linked else {}
    missing = [] if linked else [EXTERNAL]
    if lines is None:
        missing.append("lines: Material Master is not available for this company")
    if purchases is None:
        missing.append("last_purchase: Purchase Orders is not available for this company")
    if quotes is None:
        missing.append("vendor_quoted: Quotations is not available for this company")
    return lines, purchases or {}, quotes or {}, (linked, points), missing


def _row(
    line: dict[str, Any],
    history: list[dict[str, Any]],
    best: dict[str, Any] | None,
    index: tuple[dict[str, Any], dict[str, Any]],
) -> dict[str, Any]:
    from app.modules.market_rates import links

    linked, points = index
    internal = line.get("benchmark_rate_paise")
    external = links.rupee(linked.get(str(line["item_id"])), internal, points)
    benchmark = external["rate_paise"] if external else internal
    if external:
        source: str | None = (
            f"Official index: {external['commodity']} (rupee rate moved by the index)"
        )
    else:
        # The prototype's words for a material with no linked commodity.
        source = "Internal standard rate (no external index)" if internal else None
    quoted = best["unit_rate_paise"] if best else None
    vs = _bp(quoted, benchmark) if quoted is not None and benchmark else None
    return {
        "project_line_id": str(line["id"]),
        "project_id": str(line["project_id"]),
        "project_code": line.get("project_code"),
        "item_id": str(line["item_id"]),
        "item_code": line.get("item_code"),
        "description": line.get("description"),
        "uom": line.get("uom"),
        "benchmark_source": source,
        "benchmark_rate_paise": benchmark,
        "internal_standard_rate_paise": internal,
        "external_benchmark": external,
        "last_purchase_rate_paise": history[0]["unit_rate_paise"] if history else None,
        "last_purchase_on": history[0]["date"] if history else None,
        "vendor_quoted_rate_paise": quoted,
        "vendor_quoted_by": best.get("vendor") if best else None,
        "vendor_quoted_rfq": best.get("rfq_number") if best else None,
        "vs_market_bp": vs,
        "vs_market": _status(vs) if vs is not None else None,
        "movement_12m_bp": external["movement_12m_bp"] if external else None,
    }


def vendor_quotes(db: Session, actor: Principal) -> dict[str, Any]:
    """ "Vendor quotes vs market benchmark": one row per material line on the projects
    this person may see, with the latest recommended (L1) quote on an RFQ not yet
    awarded."""
    lines, purchases, quotes, index, missing = _figures(db, actor)
    rows = [
        _row(line, purchases.get(str(line["item_id"]), []), quotes.get(str(line["item_id"])), index)
        for line in lines or []
    ]
    return {
        "rows": rows,
        "above_market": sum(1 for r in rows if r["vs_market"] == "above_market"),
        "threshold_bp": ABOVE_BP,
        "not_available": missing,
    }


def source_comparison(db: Session, actor: Principal, project_line_id: uuid.UUID) -> dict[str, Any]:
    """ "Source comparison": one material line's rates side by side, in the prototype's
    order. A rate nobody has is None and is left off the prototype's chart."""
    lines, purchases, quotes, index, missing = _figures(db, actor)
    line = next((x for x in lines or [] if str(x["id"]) == str(project_line_id)), None)
    if line is None:
        raise NotAvailable()
    history = purchases.get(str(line["item_id"]), [])
    best = quotes.get(str(line["item_id"]))
    row = _row(line, history, best, index)
    sources = [
        ("previous_purchase", "Previous purchase", row["last_purchase_rate_paise"]),
        ("supplier_average", "Approved supplier avg", _average(history)),
        ("internal_standard", "Internal standard", line.get("benchmark_rate_paise")),
        ("tender", "Tender BOQ", line.get("tender_rate_paise")),
        ("capex", "CAPEX estimate", line.get("capex_rate_paise")),
        (
            "external_benchmark",
            "External benchmark",
            row["external_benchmark"]["rate_paise"] if row["external_benchmark"] else None,
        ),
        ("vendor_quoted", "Vendor quoted (best)", row["vendor_quoted_rate_paise"]),
    ]
    return {
        "line": row,
        "sources": [{"key": k, "label": label, "rate_paise": v} for k, label, v in sources],
        "purchases_counted": len(history),
        "not_available": missing,
    }
