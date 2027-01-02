"""Purchase order reminders for the Notification Center (prototype `po_ack`, `delivery`).

* **Not acknowledged**: the vendor has not confirmed an order issued at least a day ago.
  The vendor is reminded in its own portal.
* **Delivery due**: an open order is due within the company's lead time, or late. The vendor
  and the company's Engineers-in-charge are reminded. An order whose goods have all been
  accepted is not chased.

A vendor the company does not approve at the moment is sent nothing.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.principal import OrgKind, Principal
from app.modules.purchase_orders.service import (
    CAPABILITY,
    MODULE,
    OPEN_STATUSES,
    receipt_status,
)
from app.modules.vendors.public import party_refs
from app.platform.entitlements.public import is_available
from app.platform.notifications.public import (
    Recipient,
    ReminderEvent,
    ScanContext,
    register_source,
)
from app.platform.organisations.public import get_name
from app.platform.projects.public import get as get_project

IST = ZoneInfo("Asia/Kolkata")
ENGINEER = Recipient("role", "engineer_in_charge", "Engineer-in-charge")


def _reminders(db: Session, ctx: ScanContext) -> Sequence[ReminderEvent]:
    if not is_available(db, ctx.org_id, CAPABILITY):
        return []
    rows = db.execute(
        text(
            "SELECT id, number, status, project_id, vendor_org_id, issued_at, delivery_due"
            " FROM purchase_orders WHERE status = ANY(:open) ORDER BY delivery_due, number"
        ),
        {"open": list(OPEN_STATUSES)},
    ).all()
    refs = party_refs(db, ctx.org_id, {r.vendor_org_id for r in rows})
    vendors = {
        k: Recipient("vendor", str(k), v.name) for k, v in refs.items() if v.status == "approved"
    }
    company = get_name(db, ctx.org_id)
    out: list[ReminderEvent] = []
    if "po_ack" in ctx.kinds:
        for r in rows:
            issued = r.issued_at.astimezone(IST).date()
            if r.status != "issued" or issued >= ctx.today or r.vendor_org_id not in vendors:
                continue
            out.append(
                ReminderEvent(
                    kind="po_ack",
                    key=f"po_ack:{r.id}",
                    title=f"Please acknowledge purchase order {r.number}",
                    message=f"{company} sent you {r.number} on {issued:%d %b %Y} and is waiting"
                    " for you to acknowledge it.",
                    recipients=(vendors[r.vendor_org_id],),
                    due_date=issued,
                    reference=r.number,
                    channels=("inapp", "email"),
                    link_path=f"/purchase-orders/{r.id}",
                    vendor_link_path=f"/portal/purchase-orders/{r.id}",
                )
            )
    if "delivery" in ctx.kinds:
        until = ctx.today + dt.timedelta(days=ctx.lead_days["delivery"])
        out += _deliveries(db, ctx, [r for r in rows if r.delivery_due <= until], vendors, refs)
    return out


def _deliveries(
    db: Session, ctx: ScanContext, rows: list[Any], vendors: dict[Any, Recipient], refs: Any
) -> list[ReminderEvent]:
    nobody = Principal(user_id=uuid.UUID(int=0), org_id=ctx.org_id, org_kind=OrgKind.BUYER)
    received = receipt_status(db, nobody, [r.id for r in rows]) or {}
    codes: dict[Any, str | None] = {}
    out = []
    for r in rows:
        if received.get(str(r.id)) == "full":
            continue
        if r.project_id not in codes:
            project = get_project(db, r.project_id)
            codes[r.project_id] = project.code if project else None
        late = (ctx.today - r.delivery_due).days
        when = f"{r.delivery_due:%d %b %Y}"
        vendor = vendors.get(r.vendor_org_id)
        name = refs[r.vendor_org_id].name if r.vendor_org_id in refs else "the vendor"
        out.append(
            ReminderEvent(
                kind="delivery",
                key=f"delivery:{r.id}",
                title=f"Delivery overdue - {r.number}"
                if late > 0
                else f"Delivery due - {r.number}",
                message=f"{r.number} from {name} was due on {when} and is {late}"
                f" day{'s' if late != 1 else ''} late."
                if late > 0
                else f"{r.number} from {name} is due on {when}.",
                recipients=(*([vendor] if vendor else []), ENGINEER),
                priority="high" if late > 0 else "medium",
                due_date=r.delivery_due,
                project=codes[r.project_id],
                reference=r.number,
                channels=("inapp", "email"),
                link_path=f"/purchase-orders/{r.id}",
                vendor_link_path=f"/portal/purchase-orders/{r.id}",
            )
        )
    return out


register_source(MODULE, ("po_ack", "delivery"), _reminders)
