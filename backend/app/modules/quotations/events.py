"""What this module listens to.

The approval engine publishes a decision on the `order` ladder; the relay delivers it
inside the company's own tenant context, and this handler settles the award. Nothing here
reads the engine's tables, and the engine knows nothing about awards.

Registered when the module is imported, which the module registry does at start-up.
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.modules.quotations import service
from app.platform.relay.public import Event, on


@on(
    "workflow.approval_decided",
    version=1,
    consumer="quotations",
    capability=service.CAPABILITY,
)
def approval_decided(db: Session, event: Event) -> None:
    payload = event.payload
    if payload.get("owner_module") != service.MODULE:
        return  # somebody else's approval
    if payload.get("subject_type") != service.SUBJECT:
        return
    request_id = payload.get("request_id")
    outcome = payload.get("outcome")
    if not isinstance(request_id, str) or not isinstance(outcome, str):
        return
    service.apply_decision(db, request_id=uuid.UUID(request_id), outcome=outcome)
