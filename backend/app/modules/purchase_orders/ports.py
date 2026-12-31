"""The doors to Receive Material, Service Orders and Bulk Orders, which this module may use but must
not require.

A purchase order exists whether or not the company has bought Receive Material, and
`receiving` already declares `purchase_orders` as a dependency of its own, so this module
may not import it back. The composition root (`app.main.wire_purchase_orders`) registers
the reader, and a company without the receipts licence simply has none.

`reader(db, actor, po_ids)` returns the accepted quantity per order line, keyed
`"<po_id>:<line_ref>"`, exactly as `receiving.public.received_by_order` gives it, or
`None` when this company has not licensed Receive Material. Accepted means received and
not rejected: it is the figure the order screen's *received* column shows, and nothing
here recomputes it.

`arrived(db, org_id, po_id)` says whether anything has been delivered against an order: an
accepted quantity, or a delivery challan still waiting for its goods receipt. An order the
vendor has delivered against cannot be cancelled. It is False without Receive Material.

`service_desk(db, org_id, award)` makes a **service order** from an approved award for
work: a service purchase ends in a Service Order, never in a purchase order (founder,
screen 12). It returns the order's number and status, or None when the company has no
Service Orders licence, and raises `Conflict` when the order cannot be made.

`bulk_desk(db, org_id, award)` makes a **bulk order** from an approved award on a bulk RFQ,
in the same way: sites then call it off, and each call-off becomes a purchase order here.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.core.principal import Principal

ReceiptReader = Callable[[Session, Principal, list[str] | None], dict[str, Any] | None]

ArrivalReader = Callable[[Session, uuid.UUID, uuid.UUID], bool]
ServiceDesk = Callable[[Session, uuid.UUID, dict[str, Any]], dict[str, Any] | None]
BulkDesk = ServiceDesk

_receipts: ReceiptReader | None = None
_arrivals: ArrivalReader | None = None
_service_desk: ServiceDesk | None = None
_bulk_desk: BulkDesk | None = None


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


def register_arrivals(reader: ArrivalReader | None) -> None:
    global _arrivals
    _arrivals = reader


def arrived(db: Session, org_id: uuid.UUID, po_id: uuid.UUID) -> bool:
    return _arrivals is not None and _arrivals(db, org_id, po_id)


def register_service_desk(desk: ServiceDesk | None) -> None:
    global _service_desk
    _service_desk = desk


def service_order(db: Session, org_id: uuid.UUID, award: dict[str, Any]) -> dict[str, Any] | None:
    return None if _service_desk is None else _service_desk(db, org_id, award)


def register_bulk_desk(desk: BulkDesk | None) -> None:
    global _bulk_desk
    _bulk_desk = desk


def bulk_order(db: Session, org_id: uuid.UUID, award: dict[str, Any]) -> dict[str, Any] | None:
    return None if _bulk_desk is None else _bulk_desk(db, org_id, award)
