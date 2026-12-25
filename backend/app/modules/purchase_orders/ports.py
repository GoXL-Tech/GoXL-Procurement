"""The door to Receive Material, which this module may use but must not require.

A purchase order exists whether or not the company has bought Receive Material, and
`receiving` already declares `purchase_orders` as a dependency of its own, so this module
may not import it back. The composition root (`app.main.wire_purchase_orders`) registers
the reader, and a company without the receipts licence simply has none.

`reader(db, actor, po_ids)` returns the accepted quantity per order line, keyed
`"<po_id>:<line_ref>"`, exactly as `receiving.public.received_by_order` gives it, or
`None` when this company has not licensed Receive Material. Accepted means received and
not rejected: it is the figure the order screen's *received* column shows, and nothing
here recomputes it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.core.principal import Principal

ReceiptReader = Callable[[Session, Principal, list[str] | None], dict[str, Any] | None]

_receipts: ReceiptReader | None = None


def register_receipts(reader: ReceiptReader | None) -> None:
    global _receipts
    _receipts = reader


def receipts(
    db: Session, actor: Principal, po_ids: list[str] | None = None
) -> dict[str, Any] | None:
    """Accepted quantity per order line, or None when nobody can tell us."""
    if _receipts is None:
        return None
    return _receipts(db, actor, po_ids)
