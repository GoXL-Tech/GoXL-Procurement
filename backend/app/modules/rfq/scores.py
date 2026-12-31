"""The door to the vendors' performance scores, which this module may use but must not
require.

The score (out of 100: price, delivery, quality, terms - founder VP-1) is worked out by
Analytics & Reports, which depends on this module and may not be imported back. The
composition root (`app.main.wire_rfq`) registers the reader. `reader(db, actor)` returns the
score per vendor id, leaving out a vendor nobody has a score for yet, or None when the
company does not have Analytics & Reports.
"""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy.orm import Session

from app.core.principal import Principal

ScoreReader = Callable[[Session, Principal], dict[str, int] | None]

_reader: ScoreReader | None = None


def register_scores(reader: ScoreReader | None) -> None:
    global _reader
    _reader = reader


def scores(db: Session, actor: Principal) -> dict[str, int] | None:
    return None if _reader is None else _reader(db, actor)
