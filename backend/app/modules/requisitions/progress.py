"""The door to what became of a requisition after it was approved: its RFQ, award, order.

Those modules depend on this one, so they may not be imported back; the composition root
(`app.main.wire_requisitions`) registers the reader. `reader(db, actor, ids)` returns, for
each requisition that went further, its steps in order, each with what it is, its number,
its status and the id of the record. Prices are never in it: whoever may see a requisition
may not always see what it cost.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.core.principal import Principal

ProgressReader = Callable[[Session, Principal, list[uuid.UUID]], dict[str, list[dict[str, Any]]]]

_reader: ProgressReader | None = None


def register_progress(reader: ProgressReader | None) -> None:
    global _reader
    _reader = reader


def progress(
    db: Session, actor: Principal, ids: list[uuid.UUID]
) -> dict[str, list[dict[str, Any]]]:
    return _reader(db, actor, ids) if _reader is not None and ids else {}
