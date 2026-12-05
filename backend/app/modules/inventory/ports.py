"""Reads and doors for other modules (Project Teams, Requisitions, Receive Material)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class StoreInfo:
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    kind: str
    active: bool


def stores_of(db: Session, project_id: uuid.UUID) -> list[StoreInfo]:
    """The stores and sites of a project, for pickers on other screens (read only)."""
    rows = db.execute(
        text(
            "SELECT id, project_id, name, kind, active FROM inventory_stores"
            " WHERE project_id = :p ORDER BY name"
        ),
        {"p": project_id},
    ).all()
    return [StoreInfo(r.id, r.project_id, r.name, r.kind, r.active) for r in rows]
