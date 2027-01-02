"""Low stock reminders for the Notification Center (prototype `low_stock`).

Every store line at or under its minimum ("low") or with nothing left ("out of stock")
becomes one reminder: "Raise a requisition or transfer from another site". It goes to that
store's own Store Manager (BR-404: store roles act only for their own store; every Store
Manager of the company when none is named) and to the Procurement Officers. In-app only,
as in the prototype. Out of stock is high priority, low is medium.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.modules.inventory.stock import status_of
from app.platform.entitlements.public import is_available
from app.platform.notifications.public import (
    Recipient,
    ReminderEvent,
    ScanContext,
    register_source,
)
from app.platform.projects.public import get as get_project

MODULE = "inventory"
CAPABILITY = "inventory.core"
OFFICERS = Recipient("role", "procurement_officer", "Procurement Officer")


def _reminders(db: Session, ctx: ScanContext) -> Sequence[ReminderEvent]:
    if "low_stock" not in ctx.kinds or not is_available(db, ctx.org_id, CAPABILITY):
        return []
    rows = db.execute(
        text(
            "SELECT i.item_code, i.description, i.uom, i.qty, i.min_qty, s.id AS store_id,"
            " s.name AS store, s.project_id, s.manager_user_id"
            " FROM inventory_stock_items i JOIN inventory_stores s ON s.id = i.store_id"
            " WHERE s.active AND (i.qty <= 0 OR i.qty < i.min_qty)"
            " ORDER BY s.name, i.item_code"
        )
    ).all()
    codes: dict[object, str | None] = {}
    out = []
    for r in rows:
        qty, minimum = Decimal(r.qty), Decimal(r.min_qty)
        state = status_of(qty, minimum)
        if state not in ("low", "out_of_stock"):
            continue
        if r.project_id not in codes:
            project = get_project(db, r.project_id)
            codes[r.project_id] = project.code if project else None
        code = codes[r.project_id]
        manager = (
            Recipient("user", str(r.manager_user_id), "Store Manager")
            if r.manager_user_id
            else Recipient("role", "store_manager", "Store Manager")
        )
        out.append(
            ReminderEvent(
                kind="low_stock",
                key=f"low_stock:{r.store_id}:{r.item_code}:{ctx.today.isoformat()}",
                title=f"Low stock - {r.item_code}",
                message=f"{r.description} at {r.store} ({code}): {qty.normalize():f} {r.uom}"
                f" on hand vs minimum {minimum.normalize():f}. Raise a requisition or transfer"
                " from another site.",
                recipients=(manager, OFFICERS),
                priority="high" if state == "out_of_stock" else "medium",
                due_date=ctx.today,
                project=code,
                reference=r.item_code,
                channels=("inapp",),
                link_path="/inventory",
            )
        )
    return out


register_source(MODULE, ("low_stock",), _reminders)
