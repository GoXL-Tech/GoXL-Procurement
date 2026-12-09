"""Doors to modules Receive Material may use but must not require.

Service Orders and Bills & Payables are optional modules of their own: a company can have
Receive Material without them. Neither may be imported from here (only `depends_on`
modules may be), so the composition root (`app.main`) joins them through these ports.

- Service orders: `reader(db, org_id)` returns the orders whose work can be received
  (acknowledged by the vendor, not completed) with their lines, or `None` when the company
  does not have Service Orders.
- Bill desk: `desk(db, actor, **bill)` posts a site purchase's bill to Bills & Payables
  and returns it, or returns `None` when the company does not have Bills & Payables.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.core.principal import Principal

ServiceOrderReader = Callable[[Session, uuid.UUID], list[dict[str, Any]] | None]
BillDesk = Callable[..., dict[str, Any] | None]

_service_orders: ServiceOrderReader | None = None
_bill_desk: BillDesk | None = None


def register_service_orders(reader: ServiceOrderReader | None) -> None:
    global _service_orders
    _service_orders = reader


def register_bill_desk(desk: BillDesk | None) -> None:
    global _bill_desk
    _bill_desk = desk


def service_orders(db: Session, org_id: uuid.UUID) -> list[dict[str, Any]] | None:
    return None if _service_orders is None else _service_orders(db, org_id)


def send_bill(db: Session, actor: Principal, **bill: Any) -> dict[str, Any] | None:
    return None if _bill_desk is None else _bill_desk(db, actor, **bill)
