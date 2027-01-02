"""Bulk order validity reminders for the Notification Center (prototype `bulk_expiry`).

An active bulk order with quantity left that expires within 30 days: the Procurement Managers
and the Engineers-in-charge are told to call off the balance, extend it with the vendor, or
close it. After the last day no call-off is possible.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.modules.bulk_orders.service import CAPABILITY, MODULE
from app.platform.entitlements.public import is_available
from app.platform.notifications.public import (
    Recipient,
    ReminderEvent,
    ScanContext,
    register_source,
)

DAYS = 30  # the prototype's window
URGENT_DAYS = 7
WHO = (
    Recipient("role", "procurement_manager", "Procurement Manager"),
    Recipient("role", "engineer_in_charge", "Engineer-in-charge"),
)


def _reminders(db: Session, ctx: ScanContext) -> Sequence[ReminderEvent]:
    if "bulk_expiry" not in ctx.kinds or not is_available(db, ctx.org_id, CAPABILITY):
        return []
    rows = db.execute(
        text(
            "SELECT * FROM (SELECT o.id, o.number, o.description, o.uom, o.valid_till,"
            " o.quantity - o.closed_qty - coalesce((SELECT sum(c.quantity) FROM bulk_call_offs c"
            " WHERE c.bulk_order_id = o.id AND c.cancelled_at IS NULL), 0) AS balance"
            " FROM bulk_orders o WHERE o.status = 'active'"
            " AND o.valid_till BETWEEN :today AND :until) x"
            " WHERE balance > 0 ORDER BY valid_till, number"
        ),
        {"today": ctx.today, "until": ctx.today + dt.timedelta(days=DAYS)},
    ).all()
    return [
        ReminderEvent(
            kind="bulk_expiry",
            key=f"bulk_expiry:{r.number}",
            title=f"Bulk order {r.number} expires on {r.valid_till:%d %b %Y}",
            message=f"{r.description}: {Decimal(r.balance).normalize():f} {r.uom} is not called"
            " off yet. Call it off before the last day, or close the balance.",
            recipients=WHO,
            priority="high" if (r.valid_till - ctx.today).days <= URGENT_DAYS else "medium",
            due_date=r.valid_till,
            reference=r.number,
            link_path=f"/bulk-orders/{r.id}",
        )
        for r in rows
    ]


register_source(MODULE, ("bulk_expiry",), _reminders)
