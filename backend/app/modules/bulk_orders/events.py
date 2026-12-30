"""Joining a call-off to the purchase order issued for it.

Purchase Orders (Ayush) issues the order at the bulk rate from `bulk_orders.call_off_released`
and, once it does, publishes `purchase_orders.po_issued` with the call-off's id in
`call_off_id`. Until that field is sent, nothing here changes and the call-off shows "PO not
issued yet" (`po_number` None). Delivered once per event; a second delivery changes nothing.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.modules.bulk_orders import service
from app.platform.relay.public import Event, on


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


@on("purchase_orders.po_issued", version=1, consumer=service.MODULE)
def po_issued(db: Session, event: Event) -> None:
    call_off_id = _uuid(event.payload.get("call_off_id"))
    po_id = _uuid(event.payload.get("po_id"))
    if call_off_id is None or po_id is None:
        return  # an ordinary purchase order, not a call-off
    service.link_purchase_order(db, call_off_id, po_id, str(event.payload.get("number") or "")[:40])


@on("purchase_orders.po_cancelled", version=1, consumer=service.MODULE)
def po_cancelled(db: Session, event: Event) -> None:
    call_off_id = _uuid(event.payload.get("call_off_id"))
    if call_off_id is not None:
        service.cancel_call_off(db, call_off_id)


@on("purchase_orders.call_off_refused", version=1, consumer=service.MODULE)
def call_off_refused(db: Session, event: Event) -> None:
    """No order could be issued, for example because the vendor was suspended meanwhile."""
    call_off_id = _uuid(event.payload.get("call_off_id"))
    if call_off_id is not None:
        service.cancel_call_off(db, call_off_id)
