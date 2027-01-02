"""The doors to what the schedule uses but must not require.

- **Items**: the approved materials and services of a project that was not made from a BOQ.
- **Buying dates**: the procurement plan, which follows a frozen schedule. The answer is how
  many of its rows now carry a date from here, or None when the company has no planner.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.core.principal import Principal

Items = Callable[[Session, Principal, uuid.UUID], list[dict[str, Any]]]
Dates = Callable[[Session, Principal, uuid.UUID, list[dict[str, Any]]], int | None]
_items: Items | None = None
_dates: Dates | None = None


def register_items(reader: Items | None) -> None:
    global _items
    _items = reader


def register_buying_dates(writer: Dates | None) -> None:
    global _dates
    _dates = writer


def items(db: Session, actor: Principal, project_id: uuid.UUID) -> list[dict[str, Any]]:
    return [] if _items is None else _items(db, actor, project_id)


def set_buying_dates(
    db: Session, actor: Principal, project_id: uuid.UUID, rows: list[dict[str, Any]]
) -> int | None:
    return None if _dates is None else _dates(db, actor, project_id, rows)
