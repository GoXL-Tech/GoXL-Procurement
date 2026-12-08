"""Purchases made in the suite: purchase orders, counted beside the imported history.

When the approval raises a purchase order, the purchase orders module publishes
`purchase_orders.po_issued`. This module keeps its own copy of the order's lines (date,
material, unit, quantity, rate, vendor, project), read through the purchase orders' public
interface, so the analysis and the forecast never read another module's tables. A cancelled
order (`purchase_orders.po_cancelled`) leaves every figure; its lines stay on record.

The copy is taken whether or not the company has Past Data & Forecast switched on today, so
switching it on later shows the orders already made. Each line is counted once: a repeated
delivery of the same event changes nothing.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.modules.purchase_orders.public import po_lines
from app.modules.reporting.history import IST, PurchaseLine, all_lines, guess_category
from app.modules.vendors.public import party_refs
from app.platform.projects.public import get as get_project
from app.platform.relay.public import Event, on

MODULE = "reporting"
SOURCE = "purchase_orders"


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


@on("purchase_orders.po_issued", version=1, consumer=MODULE)
def po_issued(db: Session, event: Event) -> None:
    po_id = _uuid(event.payload.get("po_id"))
    if po_id is None:
        return
    vendor_id = _uuid(event.payload.get("vendor_org_id"))
    project_id = _uuid(event.payload.get("project_id"))
    vendor = party_refs(db, event.org_id, [vendor_id]).get(vendor_id) if vendor_id else None
    project = get_project(db, project_id) if project_id else None
    on_day = event.occurred_at.astimezone(IST).date()
    number = str(event.payload.get("number") or "")[:60]
    for line in po_lines(db, po_id):
        qty = Decimal(str(line["quantity"]))
        rate = int(line["basic_rate_paise"])
        if qty <= 0 or rate <= 0:
            continue
        amount = int(line["basic_value_paise"]) or int(qty * rate)
        description = str(line["description"])[:300]
        db.execute(
            text(
                "INSERT INTO reporting_live_purchases (id, org_id, po_id, po_number, line_ref,"
                " purchase_date, category, description, uom, qty, rate_paise, amount_paise,"
                " vendor_name, project_code) VALUES (:id, :org, :po, :num, :ref, :d, :cat,"
                " :desc, :uom, :qty, :rate, :amt, :vendor, :project)"
                " ON CONFLICT (org_id, po_id, line_ref) DO NOTHING"
            ),
            {
                "id": uuid.uuid4(),
                "org": event.org_id,
                "po": po_id,
                "num": number,
                "ref": int(line["line_ref"]),
                "d": on_day,
                "cat": guess_category(description),
                "desc": description,
                "uom": str(line["uom"])[:16],
                "qty": qty,
                "rate": rate,
                "amt": amount,
                "vendor": vendor.name[:200] if vendor else None,
                "project": project.code if project else None,
            },
        )


@on("purchase_orders.po_cancelled", version=1, consumer=MODULE)
def po_cancelled(db: Session, event: Event) -> None:
    po_id = _uuid(event.payload.get("po_id"))
    if po_id is None:
        return
    reason = str(event.payload.get("reason") or "")[:500] or None
    db.execute(
        text(
            "INSERT INTO reporting_live_cancellations (org_id, po_id, reason)"
            " VALUES (:org, :po, :reason) ON CONFLICT DO NOTHING"
        ),
        {"org": event.org_id, "po": po_id, "reason": reason},
    )


def live_lines(db: Session) -> list[PurchaseLine]:
    """The purchase order lines still in force (not cancelled)."""
    rows = db.execute(
        text(
            "SELECT purchase_date, category, description, uom, qty, rate_paise, amount_paise,"
            " vendor_name, project_code FROM reporting_live_purchases p"
            " WHERE NOT EXISTS (SELECT 1 FROM reporting_live_cancellations c"
            " WHERE c.org_id = p.org_id AND c.po_id = p.po_id)"
        )
    ).all()
    return [
        PurchaseLine(
            r.purchase_date,
            r.category,
            r.description,
            r.uom,
            Decimal(r.qty),
            int(r.rate_paise),
            int(r.amount_paise),
            r.vendor_name,
            r.project_code,
            SOURCE,
        )
        for r in rows
    ]


def every_line(db: Session) -> list[PurchaseLine]:
    """What the analysis and forecast count: imported history, purchase orders, and any
    other module that offers purchases."""
    return all_lines(db) + live_lines(db)
