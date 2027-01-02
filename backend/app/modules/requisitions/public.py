"""Public interface of requisitions (every module may use it).

RFQ management is the next consumer: a requisition may go to RFQ once it is approved.

    CAPABILITY                     the licence this module needs
    get(db, actor, id)             one requisition, with its live approval
    for_order(db, id)              what a purchase order line copies from it
    approved_left_for(db, id)      approved project quantity still free; None: no limit
    listing(db, actor, ...)        the requisitions this person may see
    approved_for_rfq(db, actor)    approved requisitions not yet sent to RFQ
    create(db, actor, ...)         raise a draft, as this person (the caller has checked
                                   `requisitions.raise`); submitting it stays their own act
    with_stage(db, actor, rows)    rows of `listing` with the last step each has reached
    register_progress(reader)      wiring: who says what became of it (RFQ, award, order)
    register_stores(reader)        wiring: the stores of a project a request may be for
    register_stock(reader)         wiring: who tells this module what is already in stock
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.modules.requisitions.progress import register_progress
from app.modules.requisitions.service import (
    CAPABILITY,
    approved_left_for,
    create,
    for_order,
    get,
    listing,
    summary,
    with_stage,
)
from app.modules.requisitions.stock import OnHand, register_stock, register_stores

__all__ = [
    "CAPABILITY",
    "OnHand",
    "approved_for_rfq",
    "approved_left_for",
    "create",
    "for_order",
    "get",
    "listing",
    "register_progress",
    "register_stock",
    "register_stores",
    "summary",
    "with_stage",
]


def approved_for_rfq(
    db: Session, actor: Principal, *, project_id: uuid.UUID | None = None
) -> list[dict[str, Any]]:
    """What RFQ Management may pick up. Kept here so that module never filters on this
    module's status values itself."""
    return listing(db, actor, project_id=project_id, status="approved")
