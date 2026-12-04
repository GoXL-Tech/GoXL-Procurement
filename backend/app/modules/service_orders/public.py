"""Public interface of service orders (part 1).

CAPABILITY
Event `service_orders.quantity_ordered.v1` (one per line when an order is released):
order_id, order_no, project_id, item_id (Service Master), qty, rate_paise — for the
Service Master's "awarded / balance to award" (its phase 3).
"""

from __future__ import annotations

from app.modules.service_orders.service import CAPABILITY

__all__ = ["CAPABILITY"]
