"""What this module listens to.

This is where BR-401 lives: *final award approval generates the PO automatically*. The
approval engine publishes a decision on the `order` ladder, the relay delivers it inside
the company's own tenant context, and this handler raises the purchase order from the
award that decision settled.

Nothing here reads the engine's tables, and the engine knows nothing about purchase
orders. The handler is idempotent: one purchase order per award is a database constraint,
and a repeated delivery finds the order already there.

Registered when the module is imported, which the module registry does at start-up.
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.modules.purchase_orders import service
from app.platform.relay.public import Event, on

QUOTATIONS = "quotations"
AWARD = "vendor_award"


@on(
    "workflow.approval_decided",
    version=1,
    consumer="purchase_orders",
    capability=service.CAPABILITY,
)
def approval_decided(db: Session, event: Event) -> None:
    payload = event.payload
    # The award belongs to Quotations; this module only reacts to its approvals. Anything
    # else on the `order` ladder - and every other ladder - is somebody else's business.
    if payload.get("owner_module") != QUOTATIONS or payload.get("subject_type") != AWARD:
        return
    if payload.get("outcome") != "approved":
        return
    request_id = payload.get("request_id")
    if not isinstance(request_id, str):
        return
    service.issue_from_approval(db, org_id=event.org_id, approval_id=uuid.UUID(request_id))
