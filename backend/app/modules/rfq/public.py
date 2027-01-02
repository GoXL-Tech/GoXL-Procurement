"""Public interface of RFQ Management (every module may use it).

Quotations is the next consumer: a vendor quotes against an **open** RFQ, and the portal
must be able to ask which RFQs a vendor was invited to.

    CAPABILITY                        the licence this module needs
    get(db, actor, rfq_id)            one RFQ with its vendors
    for_order(db, rfq_id)             what a purchase order copies from the RFQ
    listing(db, actor, ...)           the RFQs this person may see
    queue(db, actor)                  approved requisitions with no live RFQ
    vendors_of(db, rfq_id)            who was invited
    invitations_for_vendor(db)        vendor context: the RFQs released to this vendor
    remind(db, actor, rfq_id)         mark an open RFQ as reminded in its vendors' portals
                                      (the caller has checked `rfq.create` / `rfq.release`)
    queue(db, actor)                  approved requisitions still waiting for an RFQ
    made_for(db, req_ids)             the latest RFQ of each of these requisitions
    rfqs_of_requisition(db, req_id)   every RFQ made for one requisition
    register_awards(reader)           wiring: who says which RFQs have a standing award
    register_bulk_desk(desk)          wiring: who checks a bulk RFQ's contract
    register_call_offs(reader)        wiring: requisitions called off from a bulk order
    register_quotes(reader)           wiring: which vendors have quoted
    register_scores(reader)           wiring: the vendors' performance scores
    register_stage(reader)            wiring: who says an RFQ is in its Negotiation stage
    in_negotiation(db, rfq_id)        True while a negotiation on it is running, False, or
                                      None when the company has no Negotiation
    hold_award_or_negotiation(db, id) lock taken by the award and by a negotiation proposal
                                      so the two never pass each other
"""

from __future__ import annotations

from app.modules.rfq.awards import register_award_statuses, register_awards, register_call_offs
from app.modules.rfq.bulk import register_bulk_desk
from app.modules.rfq.negotiation import hold_award_or_negotiation, in_negotiation, register_stage
from app.modules.rfq.quotes import register_quotes
from app.modules.rfq.scores import register_scores
from app.modules.rfq.service import (
    CAPABILITY,
    for_order,
    get,
    listing,
    made_for,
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
    "hold_award_or_negotiation",
    "in_negotiation",
    "invitations_for_vendor",
    "listing",
    "made_for",
    "queue",
    "register_award_statuses",
    "register_awards",
    "register_bulk_desk",
    "register_call_offs",
    "register_quotes",
    "register_scores",
    "register_stage",
    "remind",
    "rfqs_of_requisition",
    "vendors_of",
]
