"""Public interface of RFQ Management (every module may use it).

Quotations is the next consumer: a vendor quotes against an **open** RFQ, and the portal
must be able to ask which RFQs a vendor was invited to.

    CAPABILITY                        the licence this module needs
    get(db, actor, rfq_id)            one RFQ with its vendors
    listing(db, actor, ...)           the RFQs this person may see
    vendors_of(db, rfq_id)            who was invited
"""

from __future__ import annotations

from app.modules.rfq.service import CAPABILITY, get, listing, vendors_of

__all__ = ["CAPABILITY", "get", "listing", "vendors_of"]
