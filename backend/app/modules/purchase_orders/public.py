"""Public interface of Purchase Orders.

    CAPABILITY                             the licence this module needs
    listing(db, actor, ...)                the Purchase orders tab (All / Open / Closed)
    made_from(db, rfq_ids)                 the live order of each of these RFQs, no prices
    counts(db, actor)                      the screen's count boxes
    bought(db, actor, project_id)          each line of the orders in force: value, rate, received
    committed(db, actor)                   X12: committed value per project and month
    get(db, actor, po_id)                  one order with its lines
    print_view(db, actor, po_id)           everything a PO document needs
    po_lines(db, po_id)                    X5: what goods receipt and the match read
    cancel(db, actor, po_id, reason=...)   withdraw an order, with a reason
    for_vendor(db, actor)                  vendor context: this vendor's own orders
    vendor_view(db, actor, po_id)          X3: one of them
    acknowledge(db, actor, po_id)          X4, BR-402: the vendor confirms
    record_dispatch(db, actor, po_id, ...) X4: dispatch date and LR or docket number
    register_receipts(reader)              wiring: who tells this module what arrived
    register_arrivals(reader)              wiring: has anything been delivered on an order?
    register_service_desk(desk)            wiring: who makes the service order of an award

There is deliberately **no** way to create a purchase order. It is written by the relay
handler when the `order` ladder approves an award (BR-401), and the only entry point for
that is `issue_from_approval`, which is not published here because nothing but this
module's own event handler may call it.

Aarya's goods receipt and three-way match use `po_lines` (contract X5), and what they
accept comes back through `register_receipts`, wired in the composition root: a company
without Receive Material has no receipts reader, and the order screen names the *received*
column as not available rather than showing a zero. The Vendor Portal
uses `for_vendor` and `vendor_view` (X3) and the two vendor writes (X4).
"""

from __future__ import annotations

from app.modules.purchase_orders.ports import (
    register_arrivals,
    register_bulk_desk,
    register_receipts,
    register_service_desk,
)
from app.modules.purchase_orders.service import (
    CAPABILITY,
    acknowledge,
    bought,
    cancel,
    committed,
    counts,
    for_vendor,
    get,
    listing,
    made_from,
    po_lines,
    print_view,
    record_dispatch,
    vendor_view,
)

__all__ = [
    "CAPABILITY",
    "acknowledge",
    "bought",
    "cancel",
    "committed",
    "counts",
    "for_vendor",
    "get",
    "listing",
    "made_from",
    "po_lines",
    "print_view",
    "record_dispatch",
    "register_arrivals",
    "register_bulk_desk",
    "register_receipts",
    "register_service_desk",
    "vendor_view",
]
