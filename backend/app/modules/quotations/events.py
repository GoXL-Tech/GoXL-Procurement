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
from app.modules.rfq.public import for_order
from app.platform.notifications.public import notify_many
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


@on(
    "service_orders.order_cancelled",
    version=1,
    consumer="quotations",
    capability=service.CAPABILITY,
)
def service_order_cancelled(db: Session, event: Event) -> None:
    """The service order an award led to was cancelled before release: the award no longer
    stands, so the work can be awarded again. (A cancelled purchase order says so directly:
    Purchase Orders depends on this module and calls `withdraw_award`.)"""
    approval_id, by = event.payload.get("award_approval_id"), event.payload.get("cancelled_by")
    if not isinstance(approval_id, str) or not isinstance(by, str):
        return  # an order nobody awarded
    service.withdraw_award(
        db,
        org_id=event.org_id,
        approval_id=uuid.UUID(approval_id),
        by=uuid.UUID(by),
        reason=f"service order {event.payload.get('order_no')} cancelled",
    )


@on(
    "quotations.question_answered",
    version=1,
    consumer="quotations",
    capability=service.CAPABILITY,
)
def question_answered(db: Session, event: Event) -> None:
    """Tell whoever asked. The answer itself is read on the comparison."""
    p = event.payload
    rfq = for_order(db, uuid.UUID(str(p["rfq_id"])))
    notify_many(
        db,
        org_id=event.org_id,
        recipient_user_ids=[uuid.UUID(str(p["asked_by"]))],
        source_module=service.MODULE,
        event_type="quotation_answered",
        kind="info",
        title=f"A vendor answered your question on {rfq['number']}",
        body=f"{rfq['description']}: read it on the comparison.",
        subject_type="rfq",
        subject_id=str(p["rfq_id"]),
        link_path=f"/quotations/{p['rfq_id']}",
        dedupe_key=f"quotation_answered:{p['question_id']}",
    )
