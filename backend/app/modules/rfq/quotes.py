"""The door to who has quoted, which Quotations knows and this module may not import
(Quotations depends on it). `reader(db, rfq_ids)` returns the (RFQ, vendor) pairs with a live
quote. The composition root (`app.main.wire_rfq`) registers it; without Quotations nobody
has quoted.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy.orm import Session

QuoteReader = Callable[[Session, list[uuid.UUID]], set[tuple[uuid.UUID, uuid.UUID]]]

_reader: QuoteReader | None = None


def register_quotes(reader: QuoteReader | None) -> None:
    global _reader
    _reader = reader


def quoted(db: Session, rfq_ids: list[uuid.UUID]) -> set[tuple[uuid.UUID, uuid.UUID]]:
    return _reader(db, rfq_ids) if _reader is not None and rfq_ids else set()
