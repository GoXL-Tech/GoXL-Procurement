"""The door to Quotations, which this module may use but must not require.

A requisition whose RFQ has an award waiting for approval, or approved and ordered, is
already being bought. It must not come back to the requisition queue when that RFQ is
closed, nor go out on a second RFQ, or the same need is bought twice.

`quotations` depends on this module, so it may not be imported back: the composition root
(`app.main.wire_rfq`) registers the reader. `reader(db, rfq_ids)` returns those of the
given RFQs whose award still stands. When an order is cancelled its award is withdrawn, and
the requisition can be bought again. Without Quotations nothing was ever awarded.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy.orm import Session

AwardReader = Callable[[Session, list[uuid.UUID]], set[uuid.UUID]]

_reader: AwardReader | None = None


def register_awards(reader: AwardReader | None) -> None:
    global _reader
    _reader = reader


def awarded(db: Session, rfq_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    if _reader is None or not rfq_ids:
        return set()
    return _reader(db, rfq_ids)
