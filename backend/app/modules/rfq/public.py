"""Public interface of RFQ Management (every module may use it).

Quotations is the next consumer: a vendor quotes against an **open** RFQ, and the portal
must be able to ask which RFQs a vendor was invited to.

    CAPABILITY                        the licence this module needs
    get(db, actor, rfq_id)            one RFQ with its vendors
    for_order(db, rfq_id)             what a purchase order copies from the RFQ
    listing(db, actor, ...)           the RFQs this person may see
    vendors_of(db, rfq_id)            who was invited
    invitations_for_vendor(db)        vendor context: the RFQs released to this vendor
    remind(db, actor, rfq_id)         mark an open RFQ as reminded in its vendors' portals
                                      (the caller has checked `rfq.create` / `rfq.release`)
    queue(db, actor)                  approved requisitions still waiting for an RFQ
    rfqs_of_requisition(db, req_id)   every RFQ made for one requisition
    register_awards(reader)           wiring: who says which RFQs have a standing award
    register_stage(reader)            wiring: who says an RFQ is in its Negotiation stage
"""

from __future__ import annotations

from app.modules.rfq.awards import register_awards
from app.modules.rfq.negotiation import register_stage
from app.modules.rfq.service import (
    CAPABILITY,
    for_order,
    get,
    listing,
    queue,
    remind,
    rfqs_of_requisition,
    vendors_of,
)
from app.modules.rfq.vendor_inbox import invitations_for_vendor

__all__ = [
    "CAPABILITY",
    "for_order",
    "get",
    "invitations_for_vendor",
    "listing",
    "queue",
    "register_awards",
    "register_stage",
    "remind",
    "rfqs_of_requisition",
    "vendors_of",
]
