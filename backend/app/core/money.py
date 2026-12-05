"""The one place money is rounded.

Money is whole paise everywhere in this system, but the arithmetic that produces it rarely
lands on a whole paisa: a quantity with decimals times a rate, a percentage of a budget, a
total divided back into a rate per unit.

**The rule (BRG-Q2, decided 4 Dec 2026, to be confirmed by the founder): round to the
nearest paisa, half up.** That is the common Indian accounting practice.

This lives in `core` rather than in one module because more than one module rounds money -
CAPEX budgets and quotation landed rates, so far - and two modules rounding differently
would show the same money as two different figures on two screens. If the founder wants a
different rule, this file is still the only thing that changes.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

PAISA = Decimal(1)


def to_paise(amount: Decimal) -> int:
    """Nearest paisa, half up."""
    return int(amount.quantize(PAISA, rounding=ROUND_HALF_UP))


def split(total_paise: int, shares_bp: list[int]) -> list[int]:
    """Divide an amount by basis-point shares so the parts add up to the whole exactly.

    Each share is rounded to the nearest paisa and the remainder, which is a few paise at
    most, is given to the largest share rather than left unassigned. Rounding each share on
    its own would leave the parts adding up to a rupee or two less than the total, which a
    finance team would have to explain.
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
