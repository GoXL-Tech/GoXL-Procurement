"""Telling the vendor's team about an RFQ: the "Portal" channel of an RFQ's "send via".

The RFQ module publishes `rfq.released` (with the vendors invited) and `rfq.closed`; the
relay delivers them in the **buying company's** context. Each vendor is its own company,
so the alert is written in that vendor's context, to every active user of its team, and
the buyer's context is put back afterwards. Nothing here reads the RFQ module's tables.

A vendor the company no longer approves gets nothing. Each alert has a dedupe key, so a
retried delivery never alerts anybody twice.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.db import set_tenant_context
from app.core.principal import OrgKind, Principal
from app.modules.vendor_portal import service
from app.platform.identity.public import tenant_users
from app.platform.notifications.public import notify_many
from app.platform.relay.public import Event, on

RFQ_CAPABILITY = "rfq.core"  # delivered only while the company still has RFQ Management
PO_CAPABILITY = "purchase_orders.core"


def _as_vendor(
    db: Session, buyer: uuid.UUID, vendor: uuid.UUID, rfq_id: uuid.UUID, alert: Any
) -> None:
    set_tenant_context(db, org_id=vendor, org_kind=OrgKind.VENDOR, user_id=None)
    try:
        row = next((r for r in service.invitations(db) if r["id"] == rfq_id), None)
        if row is None or row["company_org_id"] != buyer:
            return  # not released to this vendor, or the company no longer approves it
        users = [u["user_id"] for u in tenant_users(db) if u["status"] == "active"]
        alert(db, vendor, row, users)
    finally:
        set_tenant_context(db, org_id=buyer, org_kind=OrgKind.BUYER, user_id=None)


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


@on("rfq.released", version=1, consumer=service.MODULE, capability=RFQ_CAPABILITY)
def rfq_released(db: Session, event: Event) -> None:
    rfq_id = _uuid(event.payload.get("rfq_id"))
    vendors = event.payload.get("vendor_org_ids")
    if rfq_id is None or not isinstance(vendors, list):
        return

    def alert(db: Session, vendor: uuid.UUID, row: dict[str, Any], users: list[Any]) -> None:
        notify_many(
            db,
            org_id=vendor,
            recipient_user_ids=users,
            source_module=service.MODULE,
            event_type="rfq_invitation",
            kind="action",
            title=f"New RFQ {row['number']} from {row['company_name']}",
            body=f"{row['description']}: {row['quantity']} {row['uom']}. Quote by "
            f"{row['quotation_deadline'].strftime('%d %b %Y')}.",
            subject_type="rfq",
            subject_id=str(rfq_id),
            link_path=f"/portal/rfqs/{rfq_id}",
            dedupe_key=f"rfq_invitation:{rfq_id}",
        )

    for vendor in filter(None, map(_uuid, vendors)):
        _as_vendor(db, event.org_id, vendor, rfq_id, alert)


@on("rfq.closed", version=1, consumer=service.MODULE, capability=RFQ_CAPABILITY)
def rfq_closed(db: Session, event: Event) -> None:
    rfq_id = _uuid(event.payload.get("rfq_id"))
    if rfq_id is None or event.payload.get("status") != "closed":
        return  # a cancelled RFQ never reached any vendor
    from app.modules.rfq.public import vendors_of

    invited = [_uuid(v["vendor_org_id"]) for v in vendors_of(db, rfq_id) if v.get("invited_at")]

    def alert(db: Session, vendor: uuid.UUID, row: dict[str, Any], users: list[Any]) -> None:
        notify_many(
            db,
            org_id=vendor,
            recipient_user_ids=users,
            source_module=service.MODULE,
            event_type="rfq_closed",
            kind="info",
            title=f"RFQ {row['number']} from {row['company_name']} is closed",
            body="The company is no longer accepting quotations for it.",
            subject_type="rfq",
            subject_id=str(rfq_id),
            link_path=f"/portal/rfqs/{rfq_id}",
            dedupe_key=f"rfq_closed:{rfq_id}",
        )

    for vendor in filter(None, invited):
        _as_vendor(db, event.org_id, vendor, rfq_id, alert)


@on("purchase_orders.po_issued", version=1, consumer=service.MODULE, capability=PO_CAPABILITY)
def po_issued(db: Session, event: Event) -> None:
    """The approval raised a purchase order: tell the vendor's team it is waiting for their
    acknowledgement (prototype "Action required: Acknowledge PO")."""
    po_id, vendor = _uuid(event.payload.get("po_id")), _uuid(event.payload.get("vendor_org_id"))
    if po_id is None or vendor is None:
        return
    set_tenant_context(db, org_id=vendor, org_kind=OrgKind.VENDOR, user_id=None)
    try:
        # The vendor's own read of its orders; no user acts, so the principal has none.
        reader = Principal(user_id=uuid.UUID(int=0), org_id=vendor, org_kind=OrgKind.VENDOR)
        order = next((o for o in service.purchase_orders(db, reader) if o["id"] == po_id), None)
        if order is None or order["company_org_id"] != event.org_id:
            return
        users: list[Any] = [u["user_id"] for u in tenant_users(db) if u["status"] == "active"]
        notify_many(
            db,
            org_id=vendor,
            recipient_user_ids=users,
            source_module=service.MODULE,
            event_type="po_issued",
            kind="action",
            title=f"New purchase order {order['number']} from {order['company_name']}",
            body=f"{order['description']}: {order['quantity']} {order['uom']}. Delivery due "
            f"{order['delivery_due'].strftime('%d %b %Y')}. Please acknowledge it.",
            subject_type="purchase_order",
            subject_id=str(po_id),
            link_path=f"/portal/purchase-orders/{po_id}",
            dedupe_key=f"po_issued:{po_id}",
        )
    finally:
        set_tenant_context(db, org_id=event.org_id, org_kind=OrgKind.BUYER, user_id=None)
