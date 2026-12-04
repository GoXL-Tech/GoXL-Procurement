"""The one place money is rounded.

A BOQ line's value is a quantity with decimals times a rate in whole paise, so the product
is rarely a whole number of paise. The same is true of the CAPEX budget, which is the
tender value less a target saving percentage, and of each department's share of it.

**The rule (BRG-Q2, decided 4 Dec 2026, to be confirmed by the founder): round to the
nearest paisa, half up.** That is the common Indian accounting practice.

Allocations get one more rule. Rounding each department's share on its own would leave the
allocations adding up to a rupee or two less than the budget, which a finance team would
have to explain. So the shares are rounded and **the remainder goes to the largest share**:
the allocations always add up to the budget exactly.

If the founder wants a different rule, this file is the only thing that changes.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

PAISA = Decimal(1)


def to_paise(amount: Decimal) -> int:
    """Nearest paisa, half up."""
    return int(amount.quantize(PAISA, rounding=ROUND_HALF_UP))


def line_value_paise(quantity: Decimal, rate_paise: int) -> int:
    return to_paise(quantity * Decimal(rate_paise))


def after_saving_paise(tender_value_paise: int, saving_bp: int) -> int:
    """The CAPEX budget: the tender value less a target saving, in basis points."""
    kept = Decimal(10_000 - saving_bp) / Decimal(10_000)
    return to_paise(Decimal(tender_value_paise) * kept)


def split(total_paise: int, shares_bp: list[int]) -> list[int]:
    """Divide a budget by basis-point shares so the parts add up to the whole exactly.

    Each share is rounded to the nearest paisa and the remainder, which is a few paise at
    most, is given to the largest share rather than left unassigned.
    """
    if not shares_bp:
        return []
    if sum(shares_bp) != 10_000:
        raise ValueError("shares must total 100% (10000 basis points)")
    parts = [
        to_paise(Decimal(total_paise) * Decimal(share) / Decimal(10_000)) for share in shares_bp
    ]
    remainder = total_paise - sum(parts)
    if remainder:
        biggest = max(range(len(shares_bp)), key=lambda i: (shares_bp[i], -i))
        parts[biggest] += remainder
    return parts
