"""What this module listens to: the payment approval's decision on an invoice.

The relay delivers `workflow.approval_decided` inside the company's own tenant context.
Registered when the module is imported (the API module imports this file)."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.modules.invoices import service
from app.platform.relay.public import Event, on


@on(
    "workflow.approval_decided",
    version=1,
    consumer="invoices",
    capability=service.CAPABILITY,
)
def approval_decided(db: Session, event: Event) -> None:
    payload = event.payload
    if payload.get("owner_module") != service.MODULE:
        return  # somebody else's approval
    if payload.get("subject_type") != service.SUBJECT:
        return
    request_id, outcome = payload.get("request_id"), payload.get("outcome")
    if not isinstance(request_id, str) or not isinstance(outcome, str):
        return
    decided_by = payload.get("decided_by")
    service.apply_decision(
        db,
        org_id=event.org_id,
        request_id=uuid.UUID(request_id),
        outcome=outcome,
        decided_by=uuid.UUID(decided_by) if isinstance(decided_by, str) else None,
    )
