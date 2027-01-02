"""Public interface of Quotations and the comparative statement.

    CAPABILITY                       the licence this module needs
    comparison(db, actor, rfq_id)    the comparative statement: quotes, ranks, flags, counts
    quote_counts(db, rfq_ids)        live quotes per RFQ, for the RFQ queue
    quoted_vendors(db, rfq_ids)      which vendors have a live quote on which RFQ
    award_of(db, actor, rfq_id)      the award on an RFQ, or None
    approved_award(db, approval_id)  what purchase orders needs to raise the PO
    awards_approved_by(db, request)  the awards one approval decided: one, or a package's
    approval_request_of(db, id)      the approval the approvers saw for an award
    award_statuses(db, rfq_ids)      RFQ id -> pending_approval or approved
    standing_awards(db, rfq_ids)     which of these RFQs have a pending or approved award
    withdraw_award(db, ...)          its order was cancelled or could not be issued
    quotes_for_vendor(db)            vendor context: this vendor's own quotes
    submit(db, actor, rfq_id, ...)   vendor context: place the one quote
    register_reference_rates(fn)     the port the composition root wires
    register_purchase_checks(fn)     a company rule a purchase would break
    register_negotiated(reader)      wiring: who says what a negotiation settled (BR-313)

Purchase orders (Y11) uses `approved_award`: it is woken by `workflow.approval_decided` on
the `order` ladder and asks for the award that approval settled. The commercial terms come
back as the vendor quoted them, so the PO is made from the offer that was approved rather
than from anything re-entered by hand.

The Vendor Portal uses `quotes_for_vendor` for the vendor's "quotations submitted" count
and its own list of quotes.
"""

from __future__ import annotations

from app.modules.quotations.negotiation import register_negotiated
from app.modules.quotations.service import (
    CAPABILITY,
    ReferenceRates,
    approval_request_of,
    approved_award,
    award_of,
    award_statuses,
    awards_approved_by,
    comparison,
    quote_counts,
    quoted_vendors,
    quotes_for_vendor,
    reference_rates_available,
    register_purchase_checks,
    register_reference_rates,
    standing_awards,
    submit,
    unregister_reference_rates,
    withdraw_award,
)

__all__ = [
    "CAPABILITY",
    "ReferenceRates",
    "approval_request_of",
    "approved_award",
    "award_of",
    "award_statuses",
    "awards_approved_by",
    "comparison",
    "quote_counts",
    "quoted_vendors",
    "quotes_for_vendor",
    "reference_rates_available",
    "register_negotiated",
    "register_purchase_checks",
    "register_reference_rates",
    "standing_awards",
    "submit",
    "unregister_reference_rates",
    "withdraw_award",
]
