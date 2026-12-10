"""Over-procurement check (prototype `Inv.overProc`): open requisitions for items that are
already in stock, at the requisition's own project or spare at another project.

Inventory does not depend on Material Requisitions, so the open requisitions arrive
through a registered source (Receive Material registers one; it already depends on the
buying chain). With no source registered the check reports None ("not available"), never
an empty list that would read as "all clear".
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.platform.projects.public import get as get_project

# One open requisition: requisition_id, number, project_id (uuid), item_code,
# description, uom, quantity (Decimal). Already limited to what the person may see.
DemandSource = Callable[[Session, Principal], list[dict[str, Any]]]

_source: DemandSource | None = None


def register_demand_source(source: DemandSource | None) -> None:
    global _source
    _source = source


def _project_code(db: Session, project_id: uuid.UUID, cache: dict[uuid.UUID, str | None]) -> Any:
    if project_id not in cache:
        project = get_project(db, project_id)
        cache[project_id] = project.code if project else None
    return cache[project_id]


def _stock_of(db: Session, item_code: str) -> list[Any]:
    return list(
        db.execute(
            text(
                "SELECT s.project_id, i.qty, i.min_qty FROM inventory_stock_items i"
                " JOIN inventory_stores s ON s.id = i.store_id"
                " WHERE i.item_code = :c AND s.active"
            ),
            {"c": item_code.strip().upper()},
        ).all()
    )


def over_procurement(
    db: Session, principal: Principal, project_id: uuid.UUID | None = None
) -> list[dict[str, Any]] | None:
    """Each open requisition whose item is on hand at its project, or spare (above the
    minimum) at another project, with the prototype's assessment."""
    if _source is None:
        return None
    codes: dict[uuid.UUID, str | None] = {}
    stock_cache: dict[str, list[Any]] = {}
    out = []
    for req in _source(db, principal):
        if project_id is not None and req["project_id"] != project_id:
            continue
        code = str(req["item_code"]).strip().upper()
        if code not in stock_cache:
            stock_cache[code] = _stock_of(db, code)
        own = Decimal(0)
        spare: dict[uuid.UUID, Decimal] = defaultdict(Decimal)
        for r in stock_cache[code]:
            if r.project_id == req["project_id"]:
                own += Decimal(r.qty)
            elif r.qty > r.min_qty:
                spare[r.project_id] += Decimal(r.qty) - Decimal(r.min_qty)
        if own <= 0 and not spare:
            continue
        qty = Decimal(req["quantity"])
        if own >= qty:
            assessment = "Stock covers the requirement - issue from store"
        elif own > 0:
            assessment = "Partly covered - reduce quantity"
        else:
            assessment = "Transfer from other project"
        out.append(
            {
                "requisition_id": str(req["requisition_id"]),
                "requisition_number": req["number"],
                "project_id": req["project_id"],
                "project_code": _project_code(db, req["project_id"], codes),
                "item_code": code,
                "description": req["description"],
                "uom": req["uom"],
                "required_qty": str(qty),
                "own_qty": str(own),
                "elsewhere": [
                    {"project_code": _project_code(db, p, codes), "spare_qty": str(q)}
                    for p, q in sorted(spare.items(), key=lambda kv: -kv[1])
                ],
                "covered": own >= qty,
                "assessment": assessment,
            }
        )
    return out
