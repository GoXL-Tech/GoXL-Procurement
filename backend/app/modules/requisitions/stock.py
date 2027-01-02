"""The door to Inventory & Assets, which this module may use but must not require.

BR-202 and BR-203 ask a requisition to be checked against stock: when what is already on
hand covers the need, the raiser must say why the company should buy anyway. The stock is
Inventory & Assets', an optional module a company buys separately, and `requisitions`
does not depend on it - a customer who has only Material Master must still be able to
raise a requisition. So the reader is registered by the composition root
(`app.main.wire_requisitions`) and this module asks through this door.

`reader(db, actor, item_code, project_id)` returns what the project holds and what is
spare elsewhere, or `None` when there is nobody to ask: Inventory & Assets is not
installed, or this company has not licensed it. `None` is not zero. A requisition raised
where nobody keeps stock is not a requisition raised against an empty store, and the
guard stays silent rather than demanding a justification nobody can give.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.principal import Principal


@dataclass(frozen=True)
class OnHand:
    """What Inventory & Assets says about one item for one project."""

    own_qty: Decimal
    spare_elsewhere: Decimal
    uom: str | None


# The open stores of a project, which a request may be for: id -> name.
StoreReader = Callable[[Session, Principal, uuid.UUID], dict[uuid.UUID, str]]

_stores: StoreReader | None = None


def register_stores(reader: StoreReader | None) -> None:
    global _stores
    _stores = reader


def stores_for(db: Session, actor: Principal, project_id: uuid.UUID) -> dict[uuid.UUID, str]:
    return _stores(db, actor, project_id) if _stores is not None else {}


StockReader = Callable[[Session, Principal, str, uuid.UUID], OnHand | None]

_reader: StockReader | None = None


def register_stock(reader: StockReader | None) -> None:
    global _reader
    _reader = reader


def on_hand(db: Session, actor: Principal, item_code: str, project_id: uuid.UUID) -> OnHand | None:
    if _reader is None:
        return None
    return _reader(db, actor, item_code, project_id)
