"""Public interface of service orders (part 1).

CAPABILITY
Event `service_orders.quantity_ordered.v1` (one per line when an order is released):
order_id, order_no, project_id, item_id (Service Master), qty, rate_paise — for the
Service Master's "awarded / balance to award" (its phase 3).

list_orders(db, ...) -> the company's service orders with what was billed and paid (the caller
has checked `service_orders.view`).

Event `service_orders.order_released.v1`: order_id, order_no, title, vendor_org_id - for the
vendor's alert. Event `service_orders.order_cancelled.v1` (only an order made from an award):
order_id, order_no, award_approval_id, cancelled_by.

committed(db, actor) -> what is committed through released service orders, per project and
month, in the shape of `purchase_orders.public.committed`.

create_from_award(db, org_id, award) -> the service order an approved award makes; see
`awards.py` (Purchase Orders calls it, joined through `app/main.py`).

answered(db, requisition_ids) -> the live direct order of each service requisition
register_requisitions(reader) -> wiring: who checks the requisition a direct order answers

orders_for_receipt(db) -> list of acknowledged / in-progress orders with their lines, for
Receive Material's Service GRN (read in the caller's own company).
"""

from __future__ import annotations

from app.modules.service_orders.awards import create_from_award
from app.modules.service_orders.ports import register_requisitions
from app.modules.service_orders.service import (
    CAPABILITY,
    answered,
    committed,
    list_orders,
    orders_for_receipt,
)

__all__ = [
    "CAPABILITY",
    "answered",
    "committed",
    "create_from_award",
    "list_orders",
    "orders_for_receipt",
    "register_requisitions",
]
