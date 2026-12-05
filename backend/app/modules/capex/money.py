"""CAPEX's own money arithmetic. The rounding rule itself lives in `app.core.money`.

A BOQ line's value is a quantity with decimals times a rate in whole paise, and the CAPEX
budget is the tender value less a target saving percentage. Both round to the nearest
paisa, half up (BRG-Q2); `app.core.money` holds that rule, because quotations round the
same way and the two must agree.
"""

from __future__ import annotations

from decimal import Decimal

from app.core.money import to_paise


def line_value_paise(quantity: Decimal, rate_paise: int) -> int:
    return to_paise(quantity * Decimal(rate_paise))


def after_saving_paise(tender_value_paise: int, saving_bp: int) -> int:
    """The CAPEX budget: the tender value less a target saving, in basis points."""
    kept = Decimal(10_000 - saving_bp) / Decimal(10_000)
    return to_paise(Decimal(tender_value_paise) * kept)
