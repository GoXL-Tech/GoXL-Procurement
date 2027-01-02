"""The door to the requisition a direct service order answers. Requisitions and RFQ
Management are optional and are not in this module's `depends_on`; the composition root
(`app.main.wire_service_orders`) registers the reader.

`reader(db, actor, requisition_id)` returns the requisition (project_id, number), or raises
with the reason it may not be ordered directly: not for a service, not approved, already sent
to vendors.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import Conflict
from app.core.principal import Principal

RequisitionReader = Callable[[Session, Principal, uuid.UUID], dict[str, Any] | None]

_requisition: RequisitionReader | None = None


def register_requisitions(reader: RequisitionReader | None) -> None:
    global _requisition
    _requisition = reader


def requisition(db: Session, actor: Principal, requisition_id: uuid.UUID) -> dict[str, Any]:
    found = _requisition(db, actor, requisition_id) if _requisition is not None else None
    if found is None:
        raise Conflict("requisitions are not available to your company")
    return found
