"""Public interface of Receive Material (every module may use it).

    CAPABILITY                         the licence this module needs
    deliveries(db, actor)              ordered material still to come, on the projects and
                                       stores this person sees (it checks their permission)
    at_store(db, actor, store_id)      one store's goods receipts, the latest with the name of
                                       the challan's copy (it checks the permission)
    received_by_order(db, po_ids=None) accepted quantity per purchase order line,
                                       {"<po_id>:<line_ref>": "qty"} (own company)
    goods_arrived(db, po_id)           has the vendor delivered against this order?
    deliveries_by_order(db, po_ids=None) received / accepted quantity per order and receipt
                                       date, for the vendor score (own company)

Events: `receiving.grn_recorded` (v1) with the GRN, its order and line, vendor, project,
store, received / rejected / accepted quantity and date, for the three-way match and the
purchase order's received figure.
"""

from __future__ import annotations

from app.modules.receiving.service import (
    CAPABILITY,
    at_store,
    deliveries,
    deliveries_by_order,
    goods_arrived,
    received_by_order,
)

__all__ = [
    "CAPABILITY",
    "at_store",
    "deliveries",
    "deliveries_by_order",
    "goods_arrived",
    "received_by_order",
]
