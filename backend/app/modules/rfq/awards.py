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


StatusReader = Callable[[Session, list[uuid.UUID]], dict[str, str]]
_statuses: StatusReader | None = None


def register_award_statuses(reader: StatusReader | None) -> None:
    """Whether a standing award waits for approval or is approved, by RFQ id."""
    global _statuses
    _statuses = reader


def statuses(db: Session, rfq_ids: list[uuid.UUID]) -> dict[str, str]:
    return _statuses(db, rfq_ids) if _statuses is not None and rfq_ids else {}


# Bulk Orders depends on nothing here and is optional too: a requisition answered by a
# call-off from a bulk order is bought, and needs no RFQ.
CallOffReader = Callable[[Session, list[uuid.UUID]], set[uuid.UUID]]
_call_offs: CallOffReader | None = None


def register_call_offs(reader: CallOffReader | None) -> None:
    global _call_offs
    _call_offs = reader


def called_off(db: Session, requisition_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    if _call_offs is None or not requisition_ids:
        return set()
    return _call_offs(db, requisition_ids)


def awarded(db: Session, rfq_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    if _reader is None or not rfq_ids:
        return set()
    return _reader(db, rfq_ids)
