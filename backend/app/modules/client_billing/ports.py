"""The one door to what other modules know: the orders placed on a project. A company may
bill its client without having bought Purchase Orders, and then the figure is not shown."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy.orm import Session

from app.core.principal import Principal

Ordered = Callable[[Session, Principal, uuid.UUID], int | None]
_ordered: Ordered | None = None


def register_ordered(reader: Ordered | None) -> None:
    global _ordered
    _ordered = reader


def ordered(db: Session, actor: Principal, project_id: uuid.UUID) -> int | None:
    return None if _ordered is None else _ordered(db, actor, project_id)
