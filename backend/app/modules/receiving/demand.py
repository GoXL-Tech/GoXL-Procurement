"""Open requisitions for Inventory's over-procurement check (prototype `Inv.overProc`).

Inventory may not read Material Requisitions itself (it depends only on materials), so this
module, which already sits on the buying chain, hands them over. "Open" follows the
prototype: anything not rejected, cancelled or already ordered. A requisition counts as
ordered once a purchase order that is not cancelled exists for its RFQ. An order raised from
a bulk-order call-off has no RFQ, so it answers for no requisition and is passed over.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.modules.inventory.public import register_demand_source
from app.modules.materials.public import get_item
from app.modules.purchase_orders.public import listing as po_listing
from app.modules.requisitions.public import listing as requisitions
from app.modules.rfq.public import for_order as rfq_for_order

OPEN = ("draft", "pending_approval", "clarification", "approved")


def _ordered(db: Session, principal: Principal) -> set[str]:
    rfqs = {
        po["rfq_id"]
        for po in po_listing(db, principal)
        if po["status"] != "cancelled" and po["rfq_id"]
    }
    return {str(rfq_for_order(db, uuid.UUID(r))["requisition_id"]) for r in rfqs}


def open_requisitions(db: Session, principal: Principal) -> list[dict[str, Any]]:
    reqs = [
        r
        for r in requisitions(db, principal)
        if r["status"] in OPEN and r["kind"] == "material" and r["item_id"]
    ]
    if not reqs:
        return []
    ordered = _ordered(db, principal) if any(r["status"] == "approved" for r in reqs) else set()
    items: dict[str, dict[str, Any]] = {}
    out = []
    for r in reqs:
        if r["id"] in ordered:
            continue
        if r["item_id"] not in items:
            try:
                items[r["item_id"]] = get_item(db, uuid.UUID(r["item_id"]))
            except LookupError:
                continue
        out.append(
            {
                "requisition_id": r["id"],
                "number": r["number"],
                "project_id": uuid.UUID(r["project_id"]),
                "item_code": items[r["item_id"]]["item_code"],
                "description": r["description"],
                "uom": r["uom"],
                "quantity": Decimal(r["quantity"]),
            }
        )
    return out


register_demand_source(open_requisitions)
