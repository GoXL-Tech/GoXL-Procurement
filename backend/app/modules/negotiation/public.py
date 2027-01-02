"""Public interface of Negotiation & Reverse Auction (every module may use it).

    CAPABILITY                       the licence this module needs
    listing(db, actor)               the negotiations on RFQs this person may see, and their
                                     counts (the caller has checked `negotiation.view`)
    negotiated_rates(db, rfq_id)     the finalised result on an RFQ (rate per shortlisted
                                     vendor and the chosen vendor), or None - for the
                                     comparison and the award (BR-313, Quotations)
    dates(db)                        when each RFQ's negotiation began and was finalised
    in_negotiation(db, rfq_id)       whether the RFQ is in its "Negotiation" stage (RFQ)
    vendor_requests(db)              vendor context: the rounds this vendor was invited to,
                                     with its own rate and, in an auction, its own rank

Events: `negotiation.shortlist_proposed`, `negotiation.round_started` (the invited vendors,
the deadline and the kind; never a rate or the internal target),
`negotiation.round_closing_soon` (the same, for the invited vendors that have not bid yet,
sent once by the timed job `negotiation.rounds_on_time`) and `negotiation.finalised`
(every shortlisted vendor's negotiated rate and the chosen vendor). They are published in the
buying company's own context.
"""

from __future__ import annotations

from app.modules.negotiation.service import (
    CAPABILITY,
    dates,
    in_negotiation,
    listing,
    negotiated_rates,
    vendor_requests,
)

__all__ = [
    "CAPABILITY",
    "dates",
    "in_negotiation",
    "listing",
    "negotiated_rates",
    "vendor_requests",
]
