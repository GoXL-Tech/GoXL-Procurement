"""Public interface of requisitions (every module may use it).

RFQ management is the next consumer: a requisition may go to RFQ once it is approved.

    CAPABILITY                     the licence this module needs
    get(db, actor, id)             one requisition, with its live approval
    for_order(db, id)              what a purchase order line copies from it
    listing(db, actor, ...)        the requisitions this person may see
    approved_for_rfq(db, actor)    approved requisitions not yet sent to RFQ
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.modules.requisitions.service import (
    CAPABILITY,
    for_order,
    get,
    listing,
    summary,
)

__all__ = ["CAPABILITY", "approved_for_rfq", "for_order", "get", "listing", "summary"]


def approved_for_rfq(
    db: Session, actor: Principal, *, project_id: uuid.UUID | None = None
) -> list[dict[str, Any]]:
    """What RFQ Management may pick up. Kept here so that module never filters on this
    module's status values itself."""
    return listing(db, actor, project_id=project_id, status="approved")
