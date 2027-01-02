"""RFQ deadline reminders for the Notification Center (prototype `rfq_deadline`).

While an RFQ is open and its deadline is near, every invited vendor that has not quoted is
reminded in its own portal. Once the deadline has passed the portal no longer takes the
vendor to it, so the person who made the RFQ is reminded instead: award it or close it. An
RFQ with an award that stands needs nobody. A vendor not approved by the company is sent
nothing.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.modules.rfq import awards, quotes
from app.modules.rfq.service import CAPABILITY, MODULE
from app.modules.vendors.public import party_refs
from app.platform.entitlements.public import is_available
from app.platform.identity.public import tenant_users
from app.platform.notifications.public import (
    Recipient,
    ReminderEvent,
    ScanContext,
    register_source,
)
from app.platform.organisations.public import get_name


def _reminders(db: Session, ctx: ScanContext) -> Sequence[ReminderEvent]:
    if "rfq_deadline" not in ctx.kinds or not is_available(db, ctx.org_id, CAPABILITY):
        return []
    rows = db.execute(
        text(
            "SELECT id, number, description, quantity, uom, quotation_deadline, created_by"
            " FROM rfqs WHERE status = 'open' AND quotation_deadline <= :until"
            " ORDER BY quotation_deadline, number"
        ),
        {"until": ctx.today + dt.timedelta(days=ctx.lead_days["rfq"])},
    ).all()
    awarded = awards.awarded(db, [r.id for r in rows])
    rows = [r for r in rows if r.id not in awarded]
    if not rows:
        return []
    invited = db.execute(
        text("SELECT rfq_id, vendor_org_id FROM rfq_vendors WHERE rfq_id = ANY(:ids)"),
        {"ids": [r.id for r in rows]},
    ).all()
    quoted = quotes.quoted(db, [r.id for r in rows])
    refs = party_refs(db, ctx.org_id, {i.vendor_org_id for i in invited})
    company = get_name(db, ctx.org_id)
    names = {u["user_id"]: str(u["full_name"]) for u in tenant_users(db) if u["full_name"]}
    out = []
    for r in rows:
        vendors = [i.vendor_org_id for i in invited if i.rfq_id == r.id]
        by = r.quotation_deadline.strftime("%d %b %Y")
        if r.quotation_deadline < ctx.today:
            answered = sum(1 for v in vendors if (r.id, v) in quoted)
            out.append(
                ReminderEvent(
                    kind="rfq_deadline",
                    key=f"rfq_deadline:{r.id}",
                    title=f"{r.number}: the quotation deadline has passed",
                    message=f"{r.description}: quotations were due by {by} and {answered} of"
                    f" {len(vendors)} vendors quoted. Compare them and award, or close the RFQ.",
                    recipients=(Recipient("user", str(r.created_by), names.get(r.created_by)),),
                    priority="high",
                    due_date=r.quotation_deadline,
                    reference=r.number,
                    link_path=f"/rfq/{r.id}",
                )
            )
            continue
        for vendor in vendors:
            ref = refs.get(vendor)
            if (r.id, vendor) in quoted or ref is None or ref.status != "approved":
                continue
            out.append(
                ReminderEvent(
                    kind="rfq_deadline",
                    key=f"rfq_deadline:{r.id}:{vendor}",
                    title=f"Reminder: quote on {r.number} by {by}",
                    message=f"{company} is waiting for your quotation for {r.description},"
                    f" {r.quantity.normalize():f} {r.uom}. The last date is {by}.",
                    recipients=(Recipient("vendor", str(vendor), ref.name),),
                    priority="medium",
                    due_date=r.quotation_deadline,
                    reference=r.number,
                    channels=("inapp", "email"),
                    link_path=f"/rfq/{r.id}",
                    vendor_link_path=f"/portal/rfqs/{r.id}",
                )
            )
    return out


register_source(MODULE, ("rfq_deadline",), _reminders)
