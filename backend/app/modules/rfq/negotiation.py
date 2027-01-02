"""The door to Negotiation & Reverse Auction, which this module may use but must not require.

An RFQ whose quotes are being negotiated is shown in a **Negotiation** stage. Whether one
is running belongs to Negotiation, an optional module that depends on this one, so this
module may not import it back: the composition root (`app.main.wire_negotiation`)
registers the reader.

`reader(db, rfq_id)` answers True or False, or `None` where there is nobody to ask - the
company has no Negotiation licence, or it is not installed. `None` is not False: the
screen then shows no stage at all rather than claiming an RFQ is not in a negotiation
nobody could have held.

Negotiation publishes one RFQ at a time, so a listing asks once per row. If that becomes
a cost on a long queue, the thing to ask for is a reader that takes many ids - not a copy
of its tables here.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy import text
from sqlalchemy.orm import Session

StageReader = Callable[[Session, uuid.UUID], bool | None]

_reader: StageReader | None = None


def register_stage(reader: StageReader | None) -> None:
    global _reader
    _reader = reader


def in_negotiation(db: Session, rfq_id: uuid.UUID) -> bool | None:
    if _reader is None:
        return None
    return _reader(db, rfq_id)


def hold_award_or_negotiation(db: Session, rfq_id: uuid.UUID) -> None:
    """Until this transaction ends, nobody else may award this RFQ or start a negotiation
    on it. Quotations (the award) and Negotiation (the proposal) both take it before they
    check each other, so an award and a proposal clicked at the same moment run one after
    the other and the second sees the first."""
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"rfq-award-or-negotiation:{rfq_id}"},
    )
