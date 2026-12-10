"""VP-1 vendor score rule (founder decision, 10 Dec 2026): price 30, delivery 25,
quality 30, terms 15; a part with nothing to measure is left out, not scored zero."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.modules.vendors.score import band, card, on_time, overall, terms_pct

TODAY = date(2026, 12, 10)


def order(po: str, due: str, qty: str = "100", advance: int = 0, credit: int = 60) -> dict:
    return {
        "id": po,
        "status": "acknowledged",
        "delivery_due": due,
        "advance_bp": advance,
        "credit_days": credit,
        "lines": [{"quantity": qty}],
    }


def test_on_time_means_everything_arrived_by_the_due_date() -> None:
    due = date(2026, 12, 1)
    early = [
        {"received_on": "2026-11-20", "received": "60"},
        {"received_on": "2026-12-01", "received": "40"},
    ]
    late = [
        {"received_on": "2026-11-20", "received": "60"},
        {"received_on": "2026-12-03", "received": "40"},
    ]
    assert on_time(Decimal(100), due, early, TODAY) is True
    assert on_time(Decimal(100), due, late, TODAY) is False
    assert on_time(Decimal(100), due, late[:1], TODAY) is False  # short after the due date
    assert on_time(Decimal(100), date(2026, 12, 20), late[:1], TODAY) is None  # not yet due


def test_terms_follow_the_prototype_rule() -> None:
    assert terms_pct(0, 60) == 100  # 60 days' credit, no advance: full marks
    assert terms_pct(0, 0) == 60
    assert terms_pct(5000, 0) == 20  # 50% advance
    assert terms_pct(10000, 0) == 0  # never below zero


def test_the_card_weights_the_four_parts_and_leaves_out_the_unknown() -> None:
    orders = [order("a", "2026-12-01"), order("b", "2026-12-05"), order("c", "2027-01-30")]
    got = {
        "a": [{"received_on": "2026-11-30", "received": "100", "accepted": "100"}],
        "b": [{"received_on": "2026-12-08", "received": "100", "accepted": "80"}],
    }
    c = card(orders, got, [Decimal(1), Decimal("0.9")], TODAY)
    # delivery 1 of 2 counted (c is not due) = 50; quality 180/200 = 90; price 95; terms 100
    assert (c["on_time_pct"], c["quality_pct"], c["price_pct"], c["terms_pct"]) == (
        "50.0",
        "90.0",
        "95.0",
        "100.0",
    )
    assert c["score"] == round((95 * 30 + 50 * 25 + 90 * 30 + 100 * 15) / 100)
    assert (c["orders"], c["orders_counted_for_delivery"], c["orders_on_time"]) == (3, 2, 1)

    # without goods receipt, only price and terms are known, and their weights scale up
    c = card(orders, None, [Decimal(1)], TODAY)
    assert c["on_time_pct"] is None and c["quality_pct"] is None
    assert c["score"] == 100

    cancelled = {**order("d", "2026-12-01"), "status": "cancelled"}
    assert card([cancelled], {}, None, TODAY)["score"] is None


def test_bands_and_rounding() -> None:
    assert overall(dict.fromkeys(("price", "delivery", "quality", "terms"))) is None
    assert [band(s) for s in (95, 90, 85, 70, 69)] == ["90+", "90+", "80-89", "70-79", "< 70"]
