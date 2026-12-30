"""Public interface of service orders (part 1).

CAPABILITY
Event `service_orders.quantity_ordered.v1` (one per line when an order is released):
order_id, order_no, project_id, item_id (Service Master), qty, rate_paise — for the
Service Master's "awarded / balance to award" (its phase 3).

list_orders(db, ...) -> the company's service orders with what was billed and paid (the caller
has checked `service_orders.view`).

orders_for_receipt(db) -> list of acknowledged / in-progress orders with their lines, for
Receive Material's Service GRN (read in the caller's own company).
"""

from __future__ import annotations

from app.modules.service_orders.service import CAPABILITY, list_orders, orders_for_receipt

__all__ = ["CAPABILITY", "list_orders", "orders_for_receipt"]
