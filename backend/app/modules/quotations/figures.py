"""What a quote comes to, and how the quotes are ranked.

Two separate things live here, both pure: turning what a vendor offered into the figures
that are stored with the quote, and putting a set of stored quotes in order.

The rounding rule is `app.core.money` (BRG-Q2: nearest paisa, half up). Ranking is by the
**landed rate** - basic plus freight plus other charges, ex-GST, per unit - and never by
the basic rate (BR-305). A vendor with the cheapest rate and expensive freight is not L1.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.core.money import to_paise

BP = Decimal(10_000)


@dataclass(frozen=True)
class Figures:
    """What a quote comes to. Every field is whole paise."""

    basic_value_paise: int
    landed_value_paise: int
    landed_rate_paise: int
    gst_amount_paise: int
    total_paise: int


def compute(
    *,
    quantity: Decimal,
    basic_rate_paise: int,
    gst_bp: int,
    freight_paise: int,
    other_charges_paise: int,
) -> Figures:
    """The arithmetic of one quote, done once at submission.

    Freight and other charges are totals for the whole quote, not per unit, which is why
    the landed rate is the landed value divided back by the quantity rather than the basic
    rate plus something.
    """
    basic_value = to_paise(Decimal(basic_rate_paise) * quantity)
    landed_value = basic_value + freight_paise + other_charges_paise
    landed_rate = to_paise(Decimal(landed_value) / quantity)
    gst_amount = to_paise(Decimal(landed_value) * Decimal(gst_bp) / BP)
    return Figures(
        basic_value_paise=basic_value,
        landed_value_paise=landed_value,
        landed_rate_paise=landed_rate,
        gst_amount_paise=gst_amount,
        total_paise=landed_value + gst_amount,
    )


def ranked(quotes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The quotes in L1, L2, L3 order, each carrying its rank.

    Quotes with the same landed rate share a rank, and the next rank skips accordingly:
    two quotes at L1 are followed by L3. Nothing here breaks a tie on price by some other
    measure - whether a cheaper delivery or a better payment term should win is a buying
    decision, and the person makes it with the whole statement in front of them.

    A withdrawn quote keeps its place in the list but is never ranked: it is still part of
    the record of what happened, but it is not an offer any more.
    """
    live = [q for q in quotes if q["status"] == "submitted"]
    order = sorted(live, key=lambda q: (q["landed_rate_paise"], q["submitted_at"]))
    rank_of: dict[Any, int] = {}
    previous: int | None = None
    for position, quote in enumerate(order, start=1):
        rate = quote["landed_rate_paise"]
        if previous is not None and rate == previous:
            rank_of[quote["id"]] = rank_of[order[position - 2]["id"]]
        else:
            rank_of[quote["id"]] = position
        previous = rate
    out = []
    for quote in sorted(quotes, key=lambda q: (q["status"] != "submitted", q["submitted_at"])):
        row = dict(quote)
        row["rank"] = rank_of.get(quote["id"])
        out.append(row)
    return out


def spread_bp(highest_paise: int, lowest_paise: int) -> int | None:
    """How far the dearest quote sits above L1, in basis points.

    `None` where L1 is zero: a free quote has no meaningful percentage above it, and a
    division by zero is not something to paper over with a 0 that reads as "no spread".
    """
    if lowest_paise <= 0:
        return None
    return int(((Decimal(highest_paise) - Decimal(lowest_paise)) / Decimal(lowest_paise)) * BP)


def saving_against_tender_paise(
    *, tender_rate_paise: int, landed_rate_paise: int, quantity: Decimal
) -> int:
    """What the best quote saves against the tender rate, over the whole quantity.

    Negative where the best quote is dearer than the tender rate: that is a real overrun
    and the screen should be able to show it as one, not as a zero saving.
    """
    return to_paise(Decimal(tender_rate_paise - landed_rate_paise) * quantity)
