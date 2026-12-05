"""Public interface of Inventory & Assets (every module may use it).

    CAPABILITY                          the licence this module needs
    stores_of(db, project_id)           the stores and sites of a project (Project Teams,
                                        Requisitions, Receive Material pickers)
    availability(db, item_code, project_id)
                                        on hand in the project and spare elsewhere (the
                                        requisition stock guard, BR-202 / BR-203)
    receive(db, *, org_id, store_id, item_code, description, uom, qty, rate_paise,
            source_module, source_event_id, ...)
                                        stock in from a goods receipt or site purchase, once
                                        per event (BR-405); False when already counted

All run in the caller's transaction and tenant context.
"""

from __future__ import annotations

from app.modules.inventory.api import CAPABILITY
from app.modules.inventory.ports import Availability, StoreInfo, availability, stores_of
from app.modules.inventory.stock import receive

__all__ = ["CAPABILITY", "Availability", "StoreInfo", "availability", "receive", "stores_of"]
