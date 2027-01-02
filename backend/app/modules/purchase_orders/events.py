"""What this module listens to.

Three handlers, and what happens when an order may not be issued.

**BR-401** — *final award approval generates the PO automatically*. The approval engine
publishes a decision on the `order` ladder, the relay delivers it inside the company's own
tenant context, and `approval_decided` raises the purchase order from the award that
decision settled. Nothing here reads the engine's tables, and the engine knows nothing
about purchase orders. It is idempotent: one purchase order per award is a database
constraint, and a repeated delivery finds the order already there.

**The call-off order.** Bulk Orders & Site Call-offs publishes `call_off_released` with
everything the order needs at the bulk rate, and `call_off_released` raises it here. No
approval runs: the bulk order was approved at its whole value when it was placed, and a
call-off draws on that. Idempotent on the call-off, as the award side is on the award.

**Not issued.** Nothing goes to a vendor who is not approved (founder, PO-3) or beyond the
project's approved quantity. The award is then withdrawn (or the call-off given back to its
site), and whoever awarded or released it is told why, so nothing disappears silently.

**BR-402, second half** — *the buyer is notified*. The vendor's acknowledgement is written
in the vendor's own tenant, which can reach neither the buyer's outbox nor its
notifications. The SQL function publishes the fact into the buying company's stream
instead (migration 0002), and `po_acknowledged` turns it into the notice here, in the
buyer's context, where notifying is ordinary.

Registered when the module is imported, which the module registry does at start-up.
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.core.events import publish
from app.modules.purchase_orders import service
from app.modules.quotations.public import awards_approved_by
from app.platform.identity.public import user_status
from app.platform.notifications.public import notify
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
    # Several awards may have been approved as one; each becomes an order of its own.
    for approval_id in awards_approved_by(db, uuid.UUID(request_id)):
        _issue(db, event, approval_id)


def _issue(db: Session, event: Event, approval_id: uuid.UUID) -> None:
    try:
        service.issue_from_approval(db, org_id=event.org_id, approval_id=approval_id)
    except service.NotIssued as exc:
        told = service.award_not_issued(
            db, org_id=event.org_id, approval_id=approval_id, reason=str(exc)
        )
        if told is not None and user_status(db, told["recipient"]) == "active":
            notify(
                db,
                org_id=event.org_id,
                recipient_user_id=told["recipient"],
                source_module=service.MODULE,
                event_type="po_not_issued",
                kind="action",
                title=f"No order was issued for {told['rfq_number']}",
                body=f"The award was approved, but no order was issued: {exc}. Award another"
                " vendor, or close the RFQ.",
                subject_type="rfq",
                subject_id=told["rfq_id"],
                link_path=f"/rfq/{told['rfq_id']}",
                dedupe_key=f"po_not_issued:{approval_id}",
            )


@on(
    "bulk_orders.call_off_released",
    version=1,
    consumer="purchase_orders",
    capability=service.CAPABILITY,
)
def call_off_released(db: Session, event: Event) -> None:
    """Raise the order a site's call-off asked for, at the bulk rate."""
    call_off = event.payload
    try:
        service.issue_from_call_off(db, org_id=event.org_id, call_off=call_off)
    except service.NotIssued as exc:
        publish(
            db,
            module=service.MODULE,
            org_id=event.org_id,
            event_type="purchase_orders.call_off_refused",
            version=1,
            payload={"call_off_id": call_off["call_off_id"], "reason": str(exc)},
        )
        released_by = uuid.UUID(str(call_off["released_by"]))
        if user_status(db, released_by) == "active":
            notify(
                db,
                org_id=event.org_id,
                recipient_user_id=released_by,
                source_module=service.MODULE,
                event_type="po_not_issued",
                kind="action",
                title=f"No order was issued for call-off {call_off['call_off_number']}",
                body=f"{exc}. The quantity is back in the site's balance.",
                subject_type="bulk_call_off",
                subject_id=call_off["call_off_id"],
                link_path="/bulk-orders",
                dedupe_key=f"po_not_issued:{call_off['call_off_id']}",
            )


@on(
    "purchase_orders.po_acknowledged",
    version=1,
    consumer=f"{service.MODULE}.acknowledgement_notice",
    capability=service.CAPABILITY,
)
def po_acknowledged(db: Session, event: Event) -> None:
    """BR-402, second half: tell the buyer that the vendor has confirmed the order.

    The vendor's own session wrote the acknowledgement and published this event into the
    buying company's stream (migration 0002, through `outbox_publish_on_behalf`). The
    relay delivers it in that company's context, so the notice is an ordinary
    `notifications.public.notify` call here; no vendor session ever reaches the buyer's
    notifications.

    **Who is told.** BR-402 says the buyer is notified; the sources do not say which
    person, so the notice goes to the one the record already names — whoever awarded the
    order. If the founder wants the procurement group instead, this is the one line that
    changes. A person who is no longer active is skipped rather than guessed at.

    `dedupe_key` is the order, so a repeated delivery stores nothing the second time.
    """
    po_id = event.payload.get("po_id")
    if not isinstance(po_id, str):
        return
    notice = service.acknowledgement_notice(db, uuid.UUID(po_id))
    if notice is None:
        return
    recipient = notice["awarded_by"]
    if user_status(db, recipient) != "active":
        return
    due = notice["delivery_due"].strftime("%d %b %Y")
    notify(
        db,
        org_id=event.org_id,
        recipient_user_id=recipient,
        source_module=service.MODULE,
        event_type="po_acknowledged",
        kind="info",
        title=f"Purchase order {notice['number']} acknowledged by the vendor",
        body=f"The vendor has confirmed the order. Delivery is due by {due}.",
        subject_type="purchase_order",
        subject_id=po_id,
        link_path=f"/purchase-orders/{po_id}",
        dedupe_key=f"po_acknowledged:{po_id}",
    )
