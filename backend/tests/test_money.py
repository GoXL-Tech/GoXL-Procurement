"""The company-wide money rule (BRG-Q2): nearest paisa, half up.

These tests used to live with CAPEX, which was the only module rounding money. Quotations
rounds the same way - a landed rate is a total divided by a quantity - so the rule moved to
`app.core.money`, and its tests moved with it. Two modules rounding differently would show
the same money as two different figures on two screens.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.money import split, to_paise


def test_rounding_is_to_the_nearest_paisa_half_up() -> None:
    assert to_paise(Decimal("100.4")) == 100
    assert to_paise(Decimal("100.5")) == 101, "half goes up"
    assert to_paise(Decimal("100.6")) == 101


def test_shares_always_add_up_to_the_whole() -> None:
    """Rounding each share on its own would leave the parts short of the whole; the
    remainder goes to the largest share instead."""
    for total in (1, 7, 1000003, 999999999):
        parts = split(total, [3333, 3333, 3334])
        assert sum(parts) == total
    parts = split(100, [3333, 3333, 3334])
    assert sum(parts) == 100
    assert parts[2] == max(parts), "the remainder goes to the largest share"


def test_no_shares_divide_nothing() -> None:
    assert split(1000, []) == []


def test_shares_that_do_not_total_one_hundred_percent_are_refused() -> None:
    with pytest.raises(ValueError, match="100%"):
        split(1000, [5000, 4000])
