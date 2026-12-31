"""The service order an approved award makes.

A service requisition goes through the same RFQ, comparison and award as material and ends
in a Service Order (founder, screen 12; the prototype's `genPO` for a service). Purchase
Orders hands the award over through its port (`app.main.wire_purchase_orders`).

- The award was already approved on the order approval ladder, so the order is not sent
  there again: it starts **approved**.
- It is **released** to the vendor at once, as in the prototype, with the company's standard
  TDS and retention. Where the company has not set those yet (founder, S1 / S2: they come
  first), the order waits as approved, and whoever awarded it is told.
- The work was asked for in the requisition's own words, not picked from the Service
  Master, so its one line carries the RFQ number as its code and no Service Master item.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict
from app.modules.service_orders import service, standards
from app.platform.identity.public import user_status
from app.platform.notifications.public import notify


def create_from_award(db: Session, org_id: uuid.UUID, award: dict[str, Any]) -> dict[str, Any]:
    """Make, and where possible release, the order. The caller has checked the vendor. One
    order per approval: called again for the same award it returns the first one."""
    found = db.execute(
        text("SELECT order_no, status FROM service_orders WHERE award_approval_id = :a"),
        {"a": award["approval_id"]},
    ).one_or_none()
    if found is not None:
        return {"order_no": found.order_no, "status": found.status}
    if award["gst_bp"] > 2800:
        raise Conflict("the quoted GST is above 28%, which a service order cannot carry")
    if award["credit_days"] > 365:
        raise Conflict("the quoted credit is above 365 days, which a service order cannot carry")
    std = standards.get(db)
    order_no = service._next_no(db, org_id)
    order_id = uuid.uuid4()
    advance = award["advance_bp"]
    terms = (
        "Work as per approved scope, drawings and safety norms. Measurement and certification"
        " by the Engineer-in-charge before every RA bill."
        + (f" {advance / 100:g}% advance as quoted." if advance else "")
    )
    title, scope = award["title"], award["scope"]
    if len(title) > 200:  # the order's title is shorter than a requisition's: lose nothing
        scope = f"{title}\n{scope or ''}".strip()[:4000]
    start = date.today()
    db.execute(
        text(
            "INSERT INTO service_orders (id, org_id, order_no, vendor_org_id, project_id, site,"
            " title, scope, gst_bp, tds_bp, tds_section, retention_bp, pay_days, start_date,"
            " end_date, terms, created_by, status, value_paise, award_approval_id,"
            " source_reference) VALUES (:id, :o, :no, :v, :p, :site, :title, :scope, :gst,"
            " :tds, :sec, :ret, :days, :sd, :ed, :terms, :u, 'approved', 0, :a, :ref)"
        ),
        {
            "id": order_id,
            "o": org_id,
            "no": order_no,
            "v": award["vendor_org_id"],
            "p": award["project_id"],
            "site": award["site"],
            "title": title[:200],
            "scope": scope,
            "gst": award["gst_bp"],
            "tds": std["tds_bp"] if std else 0,
            "sec": std["tds_section"] if std else None,  # None: still to be set, see release
            "ret": std["retention_bp"] if std else 0,
            "days": award["credit_days"],
            "sd": start,
            "ed": start + timedelta(days=award["days"]),
            "terms": terms,
            "u": award["awarded_by"],
            "a": award["approval_id"],
            "ref": award["reference"],
        },
    )
    line = {
        "line_no": 1,
        "item_id": None,
        "service_code": award["reference"],
        "title": title[:200],
        "unit": award["unit"],
        "sac_code": award["sac_code"],
        "qty": award["qty"],
        "rate_paise": award["rate_paise"],
    }
    value = service._write_lines(db, org_id, order_id, [line])
    db.execute(
        text("UPDATE service_orders SET value_paise = :v WHERE id = :id"),
        {"v": value, "id": order_id},
    )
    service._audit(
        db,
        org_id,
        award["awarded_by"],
        "order_created",
        "service_order",
        order_id,
        reference=award["reference"],
        value_paise=value,
    )
    if std is not None:
        service._issue(db, org_id, award["awarded_by"], service._order(db, order_id))
    _tell(db, org_id, award, order_id, order_no, released=std is not None)
    return {"order_no": order_no, "status": "released" if std else "approved"}


def _tell(
    db: Session,
    org_id: uuid.UUID,
    award: dict[str, Any],
    order_id: uuid.UUID,
    order_no: str,
    *,
    released: bool,
) -> None:
    if user_status(db, award["awarded_by"]) != "active":
        return
    notify(
        db,
        org_id=org_id,
        recipient_user_id=award["awarded_by"],
        source_module=service.MODULE,
        event_type="service_order_from_award",
        kind="info" if released else "action",
        title=f"Service order {order_no} made for {award['reference']}",
        body="The award was approved and the order has gone to the vendor."
        if released
        else "The award was approved. Set the company's standard TDS and retention, then"
        " release the order to the vendor.",
        subject_type="service_order",
        subject_id=str(order_id),
        link_path=f"/service-orders/{order_id}",
        dedupe_key=f"service_order_from_award:{order_id}",
    )
