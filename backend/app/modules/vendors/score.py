"""The vendor score (founder decision VP-1, 10 Dec 2026).

One number out of 100 per vendor, from four parts, each a percentage:

    part       weight  what it measures
    price        30    how close the vendor's quotes are to the lowest (L1): L1 / their rate
    delivery     25    orders fully received by their due date, out of orders that count
    quality      30    accepted ÷ received at goods receipt
    terms        15    the payment terms on their orders (prototype rule: credit days up,
                       advance down; 60 days' credit and no advance scores full marks)

A part with nothing to measure yet (no quotes ranked, no deliveries) is left out and the
other weights are scaled up, so a new vendor is scored on what is known rather than given
a zero. With no part at all, the score is None.

This file holds only the rule. The figures come from the modules that own them: the
reports (`reporting.vendor_score`) for a company, the Vendor Portal for the vendor's view.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

WEIGHTS = {"price": 30, "delivery": 25, "quality": 30, "terms": 15}
LIVE = ("issued", "acknowledged", "closed")  # a cancelled order is not scored
# prototype Analytics "Vendor score distribution" doughnut
BANDS = ((90, "90+"), (80, "80-89"), (70, "70-79"), (0, "< 70"))


def _pct(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def terms_pct(advance_bp: int, credit_days: int) -> Decimal:
    """Prototype comparison: 6 - advance% / 12.5 + credit days / 15, kept within 0..10,
    as a percentage."""
    points = Decimal(6) - Decimal(advance_bp) / 100 / Decimal("12.5") + Decimal(credit_days) / 15
    return max(Decimal(0), min(Decimal(10), points)) * 10


def on_time(
    ordered: Decimal, due: date, deliveries: Iterable[dict[str, Any]], today: date
) -> bool | None:
    """True if everything ordered had arrived by the due date, False if it arrived late or
    is still short after it, None while the order is not yet due and not complete."""
    got = Decimal(0)
    for d in sorted(deliveries, key=lambda d: d["received_on"]):
        got += Decimal(d["received"])
        if got >= ordered:
            return date.fromisoformat(d["received_on"]) <= due
    return False if due < today else None


def card(
    orders: list[dict[str, Any]],
    deliveries: dict[str, list[dict[str, Any]]] | None,
    price_ratios: list[Decimal] | None,
    today: date,
) -> dict[str, Any]:
    """One vendor's score card.

    `orders`: their purchase orders (id, status, delivery_due, advance_bp, credit_days,
    lines with quantity). `deliveries`: {po_id: [{received_on, received, accepted}]}, None
    when goods receipt is not in use. `price_ratios`: L1 rate / their rate for each quote
    they placed that was ranked, None when quotes cannot be read.
    """
    live = [o for o in orders if o["status"] in LIVE]
    parts: dict[str, Decimal | None] = dict.fromkeys(WEIGHTS)
    counted = on_time_n = 0
    received = accepted = Decimal(0)
    if deliveries is not None:
        for o in live:
            got = deliveries.get(str(o["id"]), [])
            ordered = sum((Decimal(str(line["quantity"])) for line in o["lines"]), Decimal(0))
            due = o["delivery_due"]
            due = due if isinstance(due, date) else date.fromisoformat(due)
            verdict = on_time(ordered, due, got, today)
            if verdict is not None:
                counted += 1
                on_time_n += int(verdict)
            for d in got:
                received += Decimal(d["received"])
                accepted += Decimal(d["accepted"])
        if counted:
            parts["delivery"] = _pct(Decimal(on_time_n) * 100 / counted)
        if received:
            parts["quality"] = _pct(accepted * 100 / received)
    if price_ratios:
        parts["price"] = _pct(sum(price_ratios, Decimal(0)) * 100 / len(price_ratios))
    if live:
        terms = [terms_pct(int(o["advance_bp"]), int(o["credit_days"])) for o in live]
        parts["terms"] = _pct(sum(terms, Decimal(0)) / len(terms))
    return {
        "orders": len(live),
        "orders_counted_for_delivery": counted,
        "orders_on_time": on_time_n,
        "score": overall(parts),
        "price_pct": _str(parts["price"]),
        "delivery_pct": _str(parts["delivery"]),
        "on_time_pct": _str(parts["delivery"]),
        "quality_pct": _str(parts["quality"]),
        "terms_pct": _str(parts["terms"]),
    }


def overall(parts: dict[str, Decimal | None]) -> int | None:
    known = {k: v for k, v in parts.items() if v is not None}
    if not known:
        return None
    weight = sum(WEIGHTS[k] for k in known)
    total = sum((v * WEIGHTS[k] for k, v in known.items()), Decimal(0)) / weight
    return int(total.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def band(score: int) -> str:
    return next(label for floor, label in BANDS if score >= floor)


def _str(value: Decimal | None) -> str | None:
    return None if value is None else str(value)
