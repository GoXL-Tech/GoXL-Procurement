"""The door to Negotiation & Reverse Auction, which this module may use but must not require.

BR-313: *after negotiation the comparison refreshes with negotiated rates*. The rates are
Negotiation's, an optional module that itself depends on this one, so this module may not
import it back. The composition root (`app.main.wire_negotiation`) registers the reader.

`reader(db, rfq_id)` returns a finalised negotiation's result - a rate per shortlisted
vendor and the vendor finally chosen - or `None` when there is nothing to apply: the
company has no Negotiation licence, no negotiation was held on this RFQ, or one is still
running. A statement is only ever refreshed by a negotiation that has been **finalised**;
while one is open the quotes stand as they were submitted.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

NegotiatedReader = Callable[[Session, uuid.UUID], dict[str, Any] | None]

_reader: NegotiatedReader | None = None


def register_negotiated(reader: NegotiatedReader | None) -> None:
    global _reader
    _reader = reader


def negotiated(db: Session, rfq_id: uuid.UUID) -> dict[str, Any] | None:
    if _reader is None:
        return None
    return _reader(db, rfq_id)
