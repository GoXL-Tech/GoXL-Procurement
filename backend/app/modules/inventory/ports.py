"""Reads and doors for other modules (Project Teams, Requisitions, Receive Material)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal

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


@dataclass(frozen=True)
class Availability:
    """`Inv.avail`: what a project holds of an item, and spare stock on other projects."""

    own_qty: Decimal
    elsewhere: list[tuple[uuid.UUID, str, Decimal]]  # (store id, store name, spare quantity)
    uom: str | None


def availability(db: Session, item_code: str, project_id: uuid.UUID) -> Availability:
    """For the requisition stock guard (BR-202, BR-203): on hand in the project's stores,
    and above-minimum stock of the same item in other projects' stores. Read only."""
    rows = db.execute(
        text(
            "SELECT s.id, s.name, s.project_id, i.qty, i.min_qty, i.uom"
            " FROM inventory_stock_items i JOIN inventory_stores s ON s.id = i.store_id"
            " WHERE i.item_code = :c"
        ),
        {"c": item_code.strip().upper()},
    ).all()
    own = sum((Decimal(r.qty) for r in rows if r.project_id == project_id), Decimal(0))
    others = [
        (r.id, r.name, Decimal(r.qty) - Decimal(r.min_qty))
        for r in rows
        if r.project_id != project_id and r.qty > r.min_qty
    ]
    return Availability(own, others, rows[0].uom if rows else None)
