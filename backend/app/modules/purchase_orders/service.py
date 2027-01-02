"""Purchase orders (screen 18, the Purchase orders tab).

The founder's rule shapes the whole module: **final award approval generates the purchase
order automatically** (BR-401). Nobody types one. There is no create endpoint, and no
screen where a rate or a quantity is entered, because every figure already exists on the
quotation the `order` ladder approved - and a person typing them again is a chance for the
contract to differ from what was approved.

So a PO comes into being one way only: the engine decides on the `order` ladder, the relay
delivers `workflow.approval_decided`, and `issue_from_approval` writes the order from
`quotations.public.approved_award`.

The commercial figures are **copied**, computed values included. The purchase order is the
contract; a later change to the quotation, the RFQ or the requisition must not alter what
was ordered.

What the vendor does - acknowledge (BR-402) and record dispatch - happens through this
module's `SECURITY DEFINER` functions, because a vendor is a different tenant from the
company that owns the row.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, Forbidden, NotAvailable
from app.core.events import publish
from app.core.money import to_paise
from app.core.principal import OrgKind, Principal
from app.modules.materials.public import approved_left, record_price, record_quantity
from app.modules.purchase_orders import ports, terms
from app.modules.requisitions.public import for_order as requisition_for_order
from app.modules.rfq.public import for_order as rfq_for_order
from app.modules.vendors.public import party_refs
from app.platform.access.public import SUPER_ADMIN, user_roles
from app.platform.audit.public import record
from app.platform.organisations.public import business_model
from app.platform.projects.public import projects_of, sees_every_project
from app.platform.workflow import public as workflow

MODULE = "purchase_orders"
CAPABILITY = "purchase_orders.core"
VIEW_ALL = "purchase_orders.view_all"
CANCEL = "purchase_orders.cancel"
CLOSE = "purchase_orders.close"
RECORD = "purchase_orders.record"
TERMS = "purchase_orders.terms"
OPEN_STATUSES = ("issued", "acknowledged")

_COLUMNS = (
    "id, number, version, rfq_id, quotation_id, award_id, approval_id, project_id,"
    " vendor_org_id, status, gst_bp, freight_paise, other_charges_paise, advance_bp,"
    " credit_days, delivery_days, delivery_due, basic_value_paise, landed_value_paise,"
    " gst_amount_paise, total_paise, awarded_by, issued_at, acknowledged_at,"
    " acknowledged_by, dispatched_on, dispatch_reference, cancelled_at, cancelled_by,"
    " cancel_reason, closed_at, closed_by, close_reason, call_off_id, source_reference,"
    " terms, dispatch_vehicle, acknowledged_for_vendor, dispatch_for_vendor"
)

# Figures Aarya's goods receipt will fill in. Returned as None and named, never as 0,
# which would read as "nothing has arrived yet" when in fact nobody is recording it.
NOT_AVAILABLE = ("received",)


class NotIssued(Exception):
    """An approved purchase that may not become an order. Nothing has been written; the
    message is the reason the buyer is told."""


class NotFound(NotAvailable):
    """A purchase order this person may not see reports 404, never 403, so another
    project's orders cannot be found by guessing identifiers."""


def _receipts_for(
    db: Session, actor: Principal, po_ids: list[uuid.UUID]
) -> dict[str, dict[str, Any]] | None:
    """What has been accepted against each of these orders, from Receive Material.

    `None` when no receipts reader is wired - the company has not bought Receive
    Material, or it is not installed - and then the screen says so rather than showing a
    zero, because *nothing received* and *nobody recording receipts* are different
    statements about an order.

    The status is per order and the quantity per line. There is deliberately no single
    received quantity for a whole order: an order can carry cement in bags and steel in
    kilograms, and one number across both units would mean nothing.
    """
    if not po_ids:
        return {}
    accepted = ports.receipts(db, actor, [str(i) for i in po_ids])
    if accepted is None:
        return None
    rows = db.execute(
        text("SELECT po_id, line_ref, quantity FROM purchase_order_lines WHERE po_id = ANY(:ids)"),
        {"ids": po_ids},
    ).all()
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        key = str(r.po_id)
        got = Decimal(str(accepted.get(f"{key}:{r.line_ref}", "0")))
        entry = out.setdefault(key, {"lines_total": 0, "lines_received": 0, "by_line": {}})
        entry["lines_total"] += 1
        entry["by_line"][r.line_ref] = str(got)
        if got >= Decimal(str(r.quantity)):
            entry["lines_received"] += 1
    for entry in out.values():
        received = entry["lines_received"]
        entry["status"] = (
            "full"
            if received and received == entry["lines_total"]
            else ("part" if any(Decimal(q) > 0 for q in entry["by_line"].values()) else "none")
        )
    return out


def receipt_status(db: Session, actor: Principal, po_ids: list[uuid.UUID]) -> dict[str, str] | None:
    """none / part / full per order, or None when nobody records what arrives."""
    found = _receipts_for(db, actor, po_ids)
    return None if found is None else {po: entry["status"] for po, entry in found.items()}


def _view(
    row: Any,
    lines: list[dict[str, Any]] | None = None,
    received: dict[str, Any] | None = None,
    *,
    receipts_known: bool = False,
) -> dict[str, Any]:
    out = {
        "id": str(row.id),
        "number": row.number,
        "version": row.version,
        # An order comes from an award or from a bulk-order call-off, never both, so one
        # of these two chains is null on every row. See migration po_0003.
        "rfq_id": str(row.rfq_id) if row.rfq_id else None,
        "quotation_id": str(row.quotation_id) if row.quotation_id else None,
        "award_id": str(row.award_id) if row.award_id else None,
        "approval_id": str(row.approval_id) if row.approval_id else None,
        "source_reference": row.source_reference,
        "project_id": str(row.project_id),
        "vendor_org_id": str(row.vendor_org_id),
        "status": row.status,
        "gst_bp": row.gst_bp,
        "freight_paise": row.freight_paise,
        "other_charges_paise": row.other_charges_paise,
        "advance_bp": row.advance_bp,
        "credit_days": row.credit_days,
        "delivery_days": row.delivery_days,
        "delivery_due": row.delivery_due.isoformat(),
        "basic_value_paise": row.basic_value_paise,
        "landed_value_paise": row.landed_value_paise,
        "gst_amount_paise": row.gst_amount_paise,
        "total_paise": row.total_paise,
        "awarded_by": str(row.awarded_by),
        "issued_at": row.issued_at.isoformat(),
        "acknowledged_at": row.acknowledged_at.isoformat() if row.acknowledged_at else None,
        "dispatched_on": row.dispatched_on.isoformat() if row.dispatched_on else None,
        "dispatch_reference": row.dispatch_reference,
        "dispatch_vehicle": row.dispatch_vehicle,
        # Recorded by the company, for a vendor who told it outside the portal.
        "acknowledged_for_vendor": row.acknowledged_for_vendor,
        "dispatch_for_vendor": row.dispatch_for_vendor,
        "cancelled_at": row.cancelled_at.isoformat() if row.cancelled_at else None,
        "cancel_reason": row.cancel_reason,
        "closed_at": row.closed_at.isoformat() if row.closed_at else None,
        "closed_by": str(row.closed_by) if row.closed_by else None,
        "close_reason": row.close_reason,
        # An order that has arrived in full is not late, even before anyone closes it.
        "overdue": row.status in OPEN_STATUSES
        and row.delivery_due < dt.date.today()
        and (received or {}).get("status") != "full",
        # Receive Material, when the company has it, says what has been accepted.
        "received": received if receipts_known else None,
        # Null on an order raised from an award: it is not a call-off, which is a fact,
        # not a missing figure.
        "call_off_id": str(row.call_off_id) if row.call_off_id else None,
        "not_available": [] if receipts_known else ["received"],
    }
    if lines is not None:
        by_line = (received or {}).get("by_line", {}) if receipts_known else {}
        out["lines"] = [
            {**line, "received_quantity": by_line.get(line["line_ref"]) if receipts_known else None}
            for line in lines
        ]
    return out


def _row(db: Session, po_id: uuid.UUID, *, lock: bool = False) -> Any:
    row = db.execute(
        text(
            f"SELECT {_COLUMNS} FROM purchase_orders WHERE id = :p"  # noqa: S608
            + (" FOR UPDATE" if lock else "")
        ),
        {"p": po_id},
    ).one_or_none()
    if row is None:
        raise NotFound()
    return row


def _lines(db: Session, po_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT line_ref, item_kind, item_ref, project_line_id, description, uom,"
            " quantity, basic_rate_paise, gst_bp, basic_value_paise"
            " FROM purchase_order_lines WHERE po_id = :p ORDER BY line_ref"
        ),
        {"p": po_id},
    ).mappings()
    out = []
    for row in rows:
        line = dict(row)
        line["item_ref"] = str(line["item_ref"]) if line["item_ref"] else None
        line["project_line_id"] = str(line["project_line_id"]) if line["project_line_id"] else None
        line["quantity"] = str(line["quantity"])
        out.append(line)
    return out


# -- raising the order ------------------------------------------------------------------------


def _vendor_may_be_sent(db: Session, org_id: uuid.UUID, vendor_org_id: Any) -> None:
    vendor_id = uuid.UUID(str(vendor_org_id))
    vendor = party_refs(db, org_id, [vendor_id]).get(vendor_id)
    if vendor is None or vendor.status != "approved":
        name = vendor.name if vendor else "the vendor"
        raise NotIssued(f"{name} is not approved by your company at the moment")


def _within_approved(db: Session, project_line_id: Any, quantity: Decimal, uom: str) -> None:
    """Requisitions only ask; the approved quantity is used up when orders are issued. Two
    requisitions can each fit on their own and not together, so the last word is here."""
    if not project_line_id:
        return
    left = approved_left(db, uuid.UUID(str(project_line_id)))
    if left is not None and quantity > left:
        raise NotIssued(
            f"only {left.normalize():f} {uom} of the approved project quantity is still free"
            f" and this order is for {quantity.normalize():f}"
        )


def _report_ordered(
    db: Session,
    *,
    org_id: uuid.UUID,
    po_id: uuid.UUID,
    number: str,
    project_id: Any,
    item_id: Any,
    project_line_id: Any,
    quantity: Decimal,
    rate_paise: int,
) -> None:
    """Tell Material Master what was ordered and at what rate, in the order's own
    transaction. A small-store item is in no catalogue, so there is nothing to tell."""
    if project_line_id:
        record_quantity(
            db,
            org_id=org_id,
            project_line_id=uuid.UUID(str(project_line_id)),
            kind="ordered",
            qty=quantity,
            source_module=MODULE,
            source_event_id=f"po:{po_id}:1:ordered",
        )
    if item_id:
        record_price(
            db,
            org_id=org_id,
            item_id=uuid.UUID(str(item_id)),
            unit_rate_paise=rate_paise,
            source_module=MODULE,
            source_event_id=f"po:{po_id}:1:price",
            project_id=uuid.UUID(str(project_id)),
            po_ref=number,
        )


def _issue_service_order(
    db: Session,
    org_id: uuid.UUID,
    approval_id: uuid.UUID,
    award: dict[str, Any],
    rfq: dict[str, Any],
    requisition: dict[str, Any],
) -> None:
    try:
        with db.begin_nested():
            made = ports.service_order(
                db,
                org_id,
                {
                    "approval_id": approval_id,
                    "vendor_org_id": uuid.UUID(str(award["vendor_org_id"])),
                    "project_id": uuid.UUID(str(rfq["project_id"])),
                    "reference": rfq["number"],
                    "title": rfq["description"],
                    "scope": requisition["scope"],
                    "sac_code": requisition["sac_code"],
                    "site": requisition["location"],
                    "unit": rfq["uom"],
                    "qty": Decimal(str(award["quantity"])),
                    # With the quoted freight and other charges in it, so the order is
                    # worth what was approved.
                    "rate_paise": int(award["landed_rate_paise"]),
                    "gst_bp": int(award["gst_bp"]),
                    "advance_bp": int(award["advance_bp"]),
                    "credit_days": int(award["credit_days"]),
                    "days": int(award["delivery_days"]),
                    "awarded_by": uuid.UUID(str(award["decided_by"])),
                },
            )
    except Conflict as exc:
        raise NotIssued(str(exc)) from exc
    if made is None:
        raise NotIssued("this is work, and your company does not have Service Orders")


def _make_bulk_order(
    db: Session,
    org_id: uuid.UUID,
    approval_id: uuid.UUID,
    award: dict[str, Any],
    rfq: dict[str, Any],
) -> None:
    try:
        with db.begin_nested():
            made = ports.bulk_order(
                db,
                org_id,
                {
                    "approval_id": approval_id,
                    "rfq_id": uuid.UUID(rfq["id"]),
                    "rfq_number": rfq["number"],
                    "contract": rfq["bulk"],
                    "vendor_org_id": uuid.UUID(str(award["vendor_org_id"])),
                    "quantity": Decimal(str(award["quantity"])),
                    "rate_paise": int(award["basic_rate_paise"]),
                    "charges_paise": int(award["freight_paise"])
                    + int(award["other_charges_paise"]),
                    "gst_bp": int(award["gst_bp"]),
                    "advance_bp": int(award["advance_bp"]),
                    "credit_days": int(award["credit_days"]),
                    "awarded_by": uuid.UUID(str(award["decided_by"])),
                },
            )
    except Conflict as exc:
        raise NotIssued(str(exc)) from exc
    if made is None:
        raise NotIssued(
            "this is a bulk contract, and your company does not have Bulk Orders & Call-offs"
        )


def award_not_issued(
    db: Session, *, org_id: uuid.UUID, approval_id: uuid.UUID, reason: str
) -> dict[str, Any] | None:
    """The approved award cannot become an order: withdraw it, so that another vendor can
    be awarded, and return who must be told about which RFQ."""
    from app.modules.quotations.public import approved_award, withdraw_award

    award = approved_award(db, approval_id)
    if award is None:
        return None
    by = uuid.UUID(str(award["decided_by"]))
    withdraw_award(db, org_id=org_id, approval_id=approval_id, by=by, reason=reason)
    rfq = rfq_for_order(db, uuid.UUID(str(award["rfq_id"])))
    return {"recipient": by, "rfq_id": rfq["id"], "rfq_number": rfq["number"]}


def issue_from_approval(db: Session, *, org_id: uuid.UUID, approval_id: uuid.UUID) -> str | None:
    """Write the purchase order the approval just created (BR-401).

    Called by the relay handler, inside the company's own tenant context, with no person
    in the transaction: the order is raised by the approval, not by a user. Safe to call
    twice - one PO per award is a database constraint, and a repeat delivery finds the
    order already there and changes nothing.

    **Nothing may be issued to a vendor who is not approved** (founder, PO-3), however far
    the purchase has come, nor beyond the project's approved quantity. Then `NotIssued` is
    raised before anything is written, and the handler withdraws the award and tells the
    buyer why, so an order never silently fails to appear.

    An award for **work** ends in a Service Order instead (founder, screen 12), made by
    Service Orders through its port; an award on a **bulk RFQ** ends in a bulk order, made by
    Bulk Orders the same way. This module then has no order of its own.
    """
    from app.modules.quotations.public import approved_award

    award = approved_award(db, approval_id)
    if award is None:
        return None  # the approval was not an award of ours, or it was not approved
    existing = db.scalar(
        text("SELECT id FROM purchase_orders WHERE approval_id = :a"), {"a": approval_id}
    )
    if existing is not None:
        return str(existing)

    rfq = rfq_for_order(db, uuid.UUID(str(award["rfq_id"])))
    _vendor_may_be_sent(db, org_id, award["vendor_org_id"])
    if rfq["bulk"] is not None:
        _make_bulk_order(db, org_id, approval_id, award, rfq)
        return None
    requisition = requisition_for_order(db, uuid.UUID(str(rfq["requisition_id"])))
    if requisition["kind"] == "service":
        _issue_service_order(db, org_id, approval_id, award, rfq, requisition)
        return None
    _within_approved(
        db, requisition["project_line_id"], Decimal(str(award["quantity"])), rfq["uom"]
    )
    today = dt.date.today()
    delivery_days = int(award["delivery_days"])
    number = db.scalar(text("SELECT po_next_number(:o, :y)"), {"o": org_id, "y": today.year})
    po_id = uuid.uuid4()
    quantity = Decimal(str(award["quantity"]))

    db.execute(
        text(
            "INSERT INTO purchase_orders (id, org_id, number, rfq_id, quotation_id, award_id,"
            " approval_id, project_id, vendor_org_id, gst_bp, freight_paise,"
            " other_charges_paise, advance_bp, credit_days, delivery_days, delivery_due,"
            " basic_value_paise, landed_value_paise, gst_amount_paise, total_paise, awarded_by)"
            " VALUES (:id, :o, :no, :rfq, :q, :award, :approval, :project, :vendor, :gst,"
            " :freight, :other, :advance, :credit, :days, :due, :basic, :landed, :gst_amount,"
            " :total, :by)"
        ),
        {
            "id": po_id,
            "o": org_id,
            "no": number,
            "rfq": award["rfq_id"],
            "q": award["quotation_id"],
            "award": award["award_id"],
            "approval": approval_id,
            "project": rfq["project_id"],
            "vendor": award["vendor_org_id"],
            "gst": award["gst_bp"],
            "freight": award["freight_paise"],
            "other": award["other_charges_paise"],
            "advance": award["advance_bp"],
            "credit": award["credit_days"],
            "days": delivery_days,
            "due": today + dt.timedelta(days=delivery_days),
            "basic": award["basic_value_paise"],
            "landed": award["landed_value_paise"],
            "gst_amount": award["gst_amount_paise"],
            "total": award["total_paise"],
            "by": award["decided_by"],
        },
    )
    terms.keep_on(db, po_id)
    db.execute(
        text(
            "INSERT INTO purchase_order_lines (id, org_id, po_id, line_ref, item_kind,"
            " item_ref, project_line_id, description, uom, quantity, basic_rate_paise,"
            " gst_bp, basic_value_paise)"
            " VALUES (:id, :o, :po, 1, :kind, :item, :line, :desc, :uom, :qty, :rate, :gst,"
            " :value)"
        ),
        {
            "id": uuid.uuid4(),
            "o": org_id,
            "po": po_id,
            "kind": requisition["kind"],
            "item": requisition["item_id"],
            "line": requisition["project_line_id"],
            "desc": rfq["description"],
            "uom": rfq["uom"],
            "qty": quantity,
            "rate": award["basic_rate_paise"],
            "gst": award["gst_bp"],
            "value": award["basic_value_paise"],
        },
    )
    _report_ordered(
        db,
        org_id=org_id,
        po_id=po_id,
        number=str(number),
        project_id=rfq["project_id"],
        item_id=requisition["item_id"],
        project_line_id=requisition["project_line_id"],
        quantity=quantity,
        rate_paise=int(award["basic_rate_paise"]),
    )
    record(
        db,
        org_id=org_id,
        action="purchase_orders.issued",
        actor_user_id=uuid.UUID(str(award["decided_by"])),
        subject_type="purchase_order",
        subject_id=str(po_id),
        data={
            "number": number,
            "award_id": str(award["award_id"]),
            "approval_id": str(approval_id),
            "total_paise": int(award["total_paise"]),
        },
    )
    publish(
        db,
        module=MODULE,
        org_id=org_id,
        event_type="purchase_orders.po_issued",
        version=1,
        payload={
            "po_id": str(po_id),
            "number": number,
            "version": 1,
            "vendor_org_id": str(award["vendor_org_id"]),
            "project_id": str(rfq["project_id"]),
            "rfq_id": str(award["rfq_id"]),
            "call_off_id": None,  # this order came from an award, not from a call-off
            "total_paise": int(award["total_paise"]),
            "lines": [
                {
                    "line_ref": 1,
                    "item_kind": requisition["kind"],
                    "item_ref": requisition["item_id"],
                    "project_line_id": requisition["project_line_id"],
                    "quantity": str(quantity),
                    "unit_rate_paise": int(award["basic_rate_paise"]),
                    "gst_bp": int(award["gst_bp"]),
                }
            ],
        },
    )
    return str(po_id)


def issue_from_call_off(db: Session, *, org_id: uuid.UUID, call_off: dict[str, Any]) -> str | None:
    """Write the purchase order a bulk-order call-off just asked for.

    The second way an order comes into being, and the reason the first one's columns are
    nullable (migration po_0003). There is **no approval here and none is missing**: the
    bulk order was approved when it was placed, at its whole value, and a call-off draws
    on what was approved then. Sending every call-off back up the ladder would ask the
    same question twice.

    Called by the relay handler inside the company's own tenant context, with no person in
    the transaction: the order is raised by the release, and `awarded_by` is whoever
    released it. Safe to call twice - one order per call-off is a database constraint.

    The rate is the bulk rate, copied as the event gives it. Nothing here re-prices a
    call-off: what the company agreed when it placed the bulk order is what the vendor is
    sent. Bulk Orders checked the project's approved quantity when the site called it off.
    A vendor suspended since then is sent nothing (PO-3): `NotIssued`, as for an award.
    """
    call_off_id = call_off.get("call_off_id")
    if not isinstance(call_off_id, str):
        return None
    existing = db.scalar(
        text("SELECT id FROM purchase_orders WHERE call_off_id = :c"), {"c": call_off_id}
    )
    if existing is not None:
        return str(existing)

    _vendor_may_be_sent(db, org_id, call_off["vendor_org_id"])
    today = dt.date.today()
    required_by = dt.date.fromisoformat(str(call_off["required_by"]))
    # A call-off names the day the site needs it, not a number of days. Where that day has
    # already passed, the order is still issued - the site asked for it - and it simply
    # shows as overdue from the start rather than being quietly moved.
    delivery_days = max(0, (required_by - today).days)
    quantity = Decimal(str(call_off["quantity"]))
    rate = int(call_off["rate_paise"])
    freight = int(call_off.get("freight_paise") or 0)
    gst_bp = int(call_off["gst_bp"])
    basic = to_paise(Decimal(rate) * quantity)
    landed = basic + freight
    gst_amount = to_paise(Decimal(landed) * Decimal(gst_bp) / Decimal(10_000))
    number = db.scalar(text("SELECT po_next_number(:o, :y)"), {"o": org_id, "y": today.year})
    po_id = uuid.uuid4()
    reference = f"{call_off['call_off_number']} against bulk order {call_off['bulk_order_number']}"

    db.execute(
        text(
            "INSERT INTO purchase_orders (id, org_id, number, call_off_id, source_reference,"
            " project_id, vendor_org_id, gst_bp, freight_paise, other_charges_paise,"
            " advance_bp, credit_days, delivery_days, delivery_due, basic_value_paise,"
            " landed_value_paise, gst_amount_paise, total_paise, awarded_by)"
            " VALUES (:id, :o, :no, :call, :ref, :project, :vendor, :gst, :freight, 0,"
            " :advance, :credit, :days, :due, :basic, :landed, :gst_amount, :total, :by)"
        ),
        {
            "id": po_id,
            "o": org_id,
            "no": number,
            "call": call_off_id,
            "ref": reference,
            "project": call_off["project_id"],
            "vendor": call_off["vendor_org_id"],
            "gst": gst_bp,
            "freight": freight,
            "advance": int(call_off.get("advance_bp") or 0),
            "credit": int(call_off.get("credit_days") or 0),
            "days": delivery_days,
            "due": required_by,
            "basic": basic,
            "landed": landed,
            "gst_amount": gst_amount,
            "total": landed + gst_amount,
            "by": call_off["released_by"],
        },
    )
    terms.keep_on(db, po_id)
    db.execute(
        text(
            "INSERT INTO purchase_order_lines (id, org_id, po_id, line_ref, item_kind,"
            " item_ref, project_line_id, description, uom, quantity, basic_rate_paise,"
            " gst_bp, basic_value_paise)"
            " VALUES (:id, :o, :po, 1, 'material', :item, :line, :desc, :uom, :qty, :rate,"
            " :gst, :value)"
        ),
        {
            "id": uuid.uuid4(),
            "o": org_id,
            "po": po_id,
            "item": call_off["item_id"],
            "line": call_off.get("project_line_id"),
            "desc": call_off["description"],
            "uom": call_off["uom"],
            "qty": quantity,
            "rate": rate,
            "gst": gst_bp,
            "value": basic,
        },
    )
    _report_ordered(
        db,
        org_id=org_id,
        po_id=po_id,
        number=str(number),
        project_id=call_off["project_id"],
        item_id=call_off["item_id"],
        project_line_id=call_off.get("project_line_id"),
        quantity=quantity,
        rate_paise=rate,
    )
    record(
        db,
        org_id=org_id,
        action="purchase_orders.issued",
        actor_user_id=uuid.UUID(str(call_off["released_by"])),
        subject_type="purchase_order",
        subject_id=str(po_id),
        data={
            "number": number,
            "call_off_id": call_off_id,
            "source_reference": reference,
            "total_paise": landed + gst_amount,
        },
    )
    publish(
        db,
        module=MODULE,
        org_id=org_id,
        event_type="purchase_orders.po_issued",
        version=1,
        payload={
            "po_id": str(po_id),
            "number": number,
            "version": 1,
            "vendor_org_id": str(call_off["vendor_org_id"]),
            "project_id": str(call_off["project_id"]),
            "rfq_id": None,
            # Bulk Orders reads this to show the PO number against the call-off.
            "call_off_id": call_off_id,
            "total_paise": landed + gst_amount,
            "lines": [
                {
                    "line_ref": 1,
                    "item_kind": "material",
                    "item_ref": call_off["item_id"],
                    "project_line_id": call_off.get("project_line_id"),
                    "quantity": str(quantity),
                    "unit_rate_paise": rate,
                    "gst_bp": gst_bp,
                }
            ],
        },
    )
    return str(po_id)


# -- the buyer's side -------------------------------------------------------------------------


def _sees_all(db: Session, actor: Principal) -> bool:
    return VIEW_ALL in actor.permissions or sees_every_project(db, actor)


def _buyer_or_refuse(actor: Principal) -> None:
    if actor.org_kind is not OrgKind.BUYER:
        raise Forbidden()


def _visible(db: Session, actor: Principal, project_id: uuid.UUID) -> bool:
    return _sees_all(db, actor) or project_id in set(projects_of(db, actor.user_id))


def _po_or_refuse(db: Session, actor: Principal, po_id: uuid.UUID) -> Any:
    _buyer_or_refuse(actor)
    row = _row(db, po_id)
    if not _visible(db, actor, uuid.UUID(str(row.project_id))):
        raise NotFound()
    return row


def _scope(db: Session, actor: Principal) -> tuple[str, dict[str, Any]]:
    """The project filter for a listing: everything, or only this person's projects."""
    if _sees_all(db, actor):
        return "", {}
    return " AND project_id = ANY(:projects)", {"projects": list(projects_of(db, actor.user_id))}


def listing(
    db: Session,
    actor: Principal,
    *,
    tab: str = "all",
    project_id: uuid.UUID | None = None,
    vendor_org_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    """The Purchase orders tab: All, Open (live orders) or Closed (finished or withdrawn)."""
    _buyer_or_refuse(actor)
    where, params = _scope(db, actor)
    if tab == "open":
        where += " AND status = ANY(:statuses)"
        params["statuses"] = list(OPEN_STATUSES)
    elif tab == "closed":
        where += " AND status <> ALL(:statuses)"
        params["statuses"] = list(OPEN_STATUSES)
    if project_id is not None:
        where += " AND project_id = :p"
        params["p"] = project_id
    if vendor_org_id is not None:
        where += " AND vendor_org_id = :v"
        params["v"] = vendor_org_id
    sql = (
        f"SELECT {_COLUMNS} FROM purchase_orders"  # noqa: S608 - fixed columns and filters
        f" WHERE true{where} ORDER BY issued_at DESC"
    )
    rows = db.execute(text(sql), params).all()
    received = _receipts_for(db, actor, [r.id for r in rows])
    lines: dict[str, list[Any]] = {}
    for line in db.execute(
        text(
            "SELECT po_id, line_ref, description, uom, quantity FROM purchase_order_lines"
            " WHERE po_id = ANY(:ids) ORDER BY line_ref"
        ),
        {"ids": [r.id for r in rows]},
    ):
        lines.setdefault(str(line.po_id), []).append(line)
    return [_listed(row, lines.get(str(row.id), []), received) for row in rows]


def record_for_vendor(
    db: Session,
    actor: Principal,
    po_id: uuid.UUID,
    *,
    dispatched_on: dt.date | None = None,
    reference: str | None = None,
    vehicle: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """The company writes down what a vendor told it outside the portal: that it accepts the
    order, or, with a date, that the goods are on their way. The order says who recorded it."""
    row = _po_or_refuse(db, actor, po_id)
    if RECORD not in actor.permissions:
        raise Forbidden()
    row = _row(db, po_id, lock=True)
    if dispatched_on is None:
        if row.status != "issued":
            raise Conflict(f"a purchase order that is {row.status} cannot be acknowledged")
    else:
        if row.status != "acknowledged":
            raise Conflict("record that the vendor accepts the order first")
        if row.dispatched_on is not None:
            raise Conflict("the dispatch has already been recorded")
        if dispatched_on > dt.date.today():
            raise Conflict("a dispatch date cannot be in the future")
        if not (reference or vehicle or "").strip():
            raise Conflict("give the LR or docket number, or the vehicle number")
    changed = (
        "status = 'acknowledged', acknowledged_at = now(), acknowledged_by = :by,"
        " acknowledged_for_vendor = true"
        if dispatched_on is None
        else "dispatched_on = :on, dispatch_reference = :ref, dispatch_vehicle = :vehicle,"
        " dispatch_recorded_at = now(), dispatch_for_vendor = true"
    )
    db.execute(
        text(
            f"UPDATE purchase_orders SET {changed}, updated_at = now() WHERE id = :p"  # noqa: S608
        ),
        {
            "p": po_id,
            "by": actor.user_id,
            "on": dispatched_on,
            "ref": (reference or "").strip() or None,
            "vehicle": (vehicle or "").strip() or None,
        },
    )
    what = "accepted" if dispatched_on is None else "dispatched"
    record(
        db,
        org_id=actor.org_id,
        action=f"purchase_orders.{what}_for_vendor",
        actor_user_id=actor.user_id,
        subject_type="purchase_order",
        subject_id=str(po_id),
        data={
            "ref": row.number,
            "note": f"Recorded for the vendor: {what}" + (f". {note.strip()}" if note else ""),
        },
    )
    return get(db, actor, po_id)


def _listed(
    row: Any, lines: list[Any], received: dict[str, dict[str, Any]] | None
) -> dict[str, Any]:
    """A row of the list: also what was ordered, how much of it has come and how late it is."""
    mine = (received or {}).get(str(row.id))
    out = _view(row, received=mine, receipts_known=received is not None)
    out["items"] = [
        {"description": x.description, "quantity": str(x.quantity), "uom": x.uom} for x in lines
    ]
    # Each line counts the same: bags and kilograms cannot be added together.
    shares = [
        min(Decimal(1), Decimal(mine["by_line"][x.line_ref]) / x.quantity) for x in lines if mine
    ]
    out["received_pct"] = (
        int(sum(shares) * 100 / len(shares)) if shares else (0 if received is not None else None)
    )
    out["days_late"] = (dt.date.today() - row.delivery_due).days if out["overdue"] else None
    return out


def made_from(db: Session, rfq_ids: list[uuid.UUID]) -> list[dict[str, Any]]:
    """The live order of each of these RFQs: its number and status, never its price."""
    rows = db.execute(
        text(
            "SELECT rfq_id, id, number, status, delivery_due FROM purchase_orders"
            " WHERE rfq_id = ANY(CAST(:ids AS uuid[])) AND status <> 'cancelled'"
        ),
        {"ids": [str(i) for i in rfq_ids]},
    )
    return [dict(r) for r in rows.mappings()]


def counts(db: Session, actor: Principal, *, project_id: uuid.UUID | None = None) -> dict[str, Any]:
    """The screen's count boxes: live orders and their value, how many are waiting for the
    vendor to acknowledge, and how many are past their delivery date.

    "Invoices to action" is Aarya's half of the screen and is not counted here.
    """
    _buyer_or_refuse(actor)
    where, params = _scope(db, actor)
    params["statuses"] = list(OPEN_STATUSES)
    if project_id is not None:
        where += " AND project_id = :only"
        params["only"] = project_id
    sql = (
        "SELECT count(*) FILTER (WHERE status = ANY(:statuses)) AS live,"  # noqa: S608
        " coalesce(sum(total_paise) FILTER (WHERE status = ANY(:statuses)), 0) AS value,"
        " count(*) FILTER (WHERE status = 'issued') AS awaiting_acknowledgement,"
        " array_agg(id) FILTER (WHERE status = ANY(:statuses)"
        "   AND delivery_due < current_date) AS past_due"
        f" FROM purchase_orders WHERE true{where}"
    )
    row = db.execute(text(sql), params).one()
    past_due = list(row.past_due or [])
    arrived = (receipt_status(db, actor, past_due) or {}) if past_due else {}
    return {
        "live": int(row.live),
        "live_value_paise": int(row.value),
        "awaiting_acknowledgement": int(row.awaiting_acknowledgement),
        "overdue": sum(1 for i in past_due if arrived.get(str(i)) != "full"),
    }


COMMITTED_STATUSES = ("issued", "acknowledged", "closed")


def committed(
    db: Session, actor: Principal, *, project_id: uuid.UUID | None = None
) -> dict[str, Any]:
    """What this company has **committed** through purchase orders, per project and per month.

    Committed means an order exists: `issued`, `acknowledged` or `closed`. A **cancelled**
    order is left out, because a withdrawn order commits nothing. This is deliberately not
    the same figure as `counts()["live_value_paise"]`, which is only what is still open -
    a delivered and closed order is money committed, and a budget that forgot it would
    read as unspent.

    The value is the goods with freight and other charges, **ex-GST**: a CAPEX budget is
    made from tender rates, which carry no GST either.

    It is **not** money spent. What was actually received and invoiced is goods receipts
    and invoices, neither of which exists; a caller that needs "actual" must say so is
    missing rather than show this figure in its place.

    There is no per-department figure here: a purchase order carries its project, not a
    department, and this module may not read another module's tables to find one.
    """
    _buyer_or_refuse(actor)
    where, params = _scope(db, actor)
    params["statuses"] = list(COMMITTED_STATUSES)
    if project_id is not None:
        where += " AND project_id = :only"
        params["only"] = project_id
    rows = db.execute(
        text(
            "SELECT project_id, count(*) AS orders,"  # noqa: S608
            " coalesce(sum(landed_value_paise), 0) AS committed"
            f" FROM purchase_orders WHERE status = ANY(:statuses){where}"
            " GROUP BY project_id"
        ),
        params,
    ).all()
    months = db.execute(
        text(
            "SELECT to_char(date_trunc('month', issued_at), 'YYYY-MM') AS month,"  # noqa: S608
            " count(*) AS orders, coalesce(sum(landed_value_paise), 0) AS committed"
            f" FROM purchase_orders WHERE status = ANY(:statuses){where}"
            " GROUP BY 1 ORDER BY 1"
        ),
        params,
    ).all()
    return {
        "projects": [
            {
                "project_id": str(r.project_id),
                "orders": int(r.orders),
                "committed_paise": int(r.committed),
            }
            for r in rows
        ],
        "by_month": [
            {"month": r.month, "orders": int(r.orders), "committed_paise": int(r.committed)}
            for r in months
        ],
        "total_committed_paise": sum(int(r.committed) for r in rows),
    }


def bought(
    db: Session, actor: Principal, project_id: uuid.UUID | None = None
) -> list[dict[str, Any]]:
    """Every line of the orders in force: its value ex-GST, its rate, and what of it has been
    accepted at site (None when nobody records receipts). Newest order first. Freight and
    other charges belong to an order, not to a line, and are not in these values."""
    _buyer_or_refuse(actor)
    where, params = _scope(db, actor)
    params["statuses"] = list(COMMITTED_STATUSES)
    if project_id is not None:
        where += " AND project_id = :only"
        params["only"] = project_id
    orders = {
        r.id: r
        for r in db.execute(
            text(
                "SELECT id, project_id, issued_at FROM purchase_orders"  # noqa: S608
                f" WHERE status = ANY(:statuses){where}"
            ),
            params,
        )
    }
    if not orders:
        return []
    received = _receipts_for(db, actor, list(orders))
    rows = db.execute(
        text(
            "SELECT po_id, line_ref, project_line_id, quantity, basic_rate_paise,"
            " basic_value_paise FROM purchase_order_lines WHERE po_id = ANY(:ids)"
        ),
        {"ids": list(orders)},
    ).all()
    rows = sorted(rows, key=lambda r: orders[r.po_id].issued_at, reverse=True)
    out = []
    for r in rows:
        came = None
        if received is not None:
            by_line = received.get(str(r.po_id), {}).get("by_line", {})
            came = Decimal(str(by_line.get(r.line_ref, 0)))
        out.append(
            {
                "project_id": str(orders[r.po_id].project_id),
                "project_line_id": str(r.project_line_id) if r.project_line_id else None,
                "quantity": r.quantity,
                "received": came,
                "rate_paise": r.basic_rate_paise,
                "value_paise": r.basic_value_paise,
                "received_paise": None if came is None else to_paise(came * r.basic_rate_paise),
            }
        )
    return out


def get(db: Session, actor: Principal, po_id: uuid.UUID) -> dict[str, Any]:
    row = _po_or_refuse(db, actor, po_id)
    received = _receipts_for(db, actor, [po_id])
    return _view(
        row,
        _lines(db, po_id),
        received=(received or {}).get(str(po_id)),
        receipts_known=received is not None,
    )


def print_view(db: Session, actor: Principal, po_id: uuid.UUID) -> dict[str, Any]:
    """Everything a purchase order document needs, for the front end to render or save.

    No PDF is generated here: the front end already renders the screen, and a second
    document pipeline in the back end would be another thing to keep in step for nothing.

    The document carries no receipts, whether or not the company records them: a purchase
    order is what was ordered and agreed, and what has arrived since belongs on the screen
    and on the goods receipt, not on the order the vendor was sent.
    """
    from app.modules.quotations.public import approval_request_of

    row = _po_or_refuse(db, actor, po_id)
    request_id = approval_request_of(db, row.approval_id) if row.approval_id else None
    vendor_id = uuid.UUID(str(row.vendor_org_id))
    vendor = party_refs(db, actor.org_id, [vendor_id]).get(vendor_id)
    # A call-off order has no RFQ and no approval of its own: it names the call-off and
    # the bulk order it draws on, which is the whole of its provenance.
    rfq = rfq_for_order(db, uuid.UUID(str(row.rfq_id))) if row.rfq_id else None
    return {
        "purchase_order": _view(row, _lines(db, po_id)),
        "rfq_number": rfq["number"] if rfq else None,
        "required_by": rfq["required_by"].isoformat() if rfq else row.delivery_due.isoformat(),
        # The approval chain itself belongs to the engine; the screen links to it by id.
        "approval_id": str(request_id) if request_id else None,
        "approved_by": workflow.signatures(db, request_id) if request_id else [],
        "vendor": {"name": vendor.name, "gstin": vendor.gstin, "city": vendor.city}
        if vendor
        else None,
        "terms": row.terms,
        "source_reference": row.source_reference,
    }


def po_lines(db: Session, po_id: uuid.UUID) -> list[dict[str, Any]]:
    """Contract X5: what goods receipt and the three-way match read.

    No `actor`: the callers are Aarya's modules working inside the company's own tenant
    session, where row-level security has already confined the read.
    """
    return _lines(db, po_id)


def acknowledgement_notice(db: Session, po_id: uuid.UUID) -> dict[str, Any] | None:
    """What BR-402's notice needs, read in the buying company's own tenant session.

    No `actor`: the caller is this module's relay handler, where row-level security has
    already confined the read to the company the event belongs to. Returns None when the
    order is not there or is no longer acknowledged — a delivery can arrive after the
    company has cancelled the order, and then there is nothing to announce.
    """
    row = db.execute(
        text(
            "SELECT number, awarded_by, delivery_due FROM purchase_orders"
            " WHERE id = :p AND status = 'acknowledged'"
        ),
        {"p": po_id},
    ).one_or_none()
    if row is None:
        return None
    return {
        "number": row.number,
        "awarded_by": row.awarded_by,
        "delivery_due": row.delivery_due,
    }


def cancel(db: Session, actor: Principal, po_id: uuid.UUID, *, reason: str) -> dict[str, Any]:
    """Withdraw a purchase order, with a reason that is kept.

    Only while nothing has been delivered against it: once goods have arrived the vendor
    must be able to bill for them, and a cancelled order cannot be billed. The vendor is
    told, the quantity is free again on the project, and the award no longer stands, so
    the need can be bought again.

    This is the only way out: a PO cannot be edited, because it is the contract and a
    revision raises a question nobody has answered (does it go back up the `order` ladder,
    and from what value?). Cancel and award again is the honest path until it is answered.
    """
    row = _po_or_refuse(db, actor, po_id)
    if CANCEL not in actor.permissions:
        raise Forbidden()
    if not reason.strip():
        raise Conflict("a cancelled purchase order carries a reason")
    if row.status not in OPEN_STATUSES:
        raise Conflict(f"a purchase order that is {row.status} cannot be cancelled")
    if ports.arrived(db, actor.org_id, po_id):
        raise Conflict(
            "goods have already arrived against this order, so it cannot be cancelled:"
            " the vendor must be able to bill for them"
        )
    # Again, now that a delivery being recorded at this moment has been waited for.
    row = _row(db, po_id, lock=True)
    if row.status not in OPEN_STATUSES:
        raise Conflict(f"a purchase order that is {row.status} cannot be cancelled")
    lines = _lines(db, po_id)
    db.execute(
        text(
            "UPDATE purchase_orders SET status = 'cancelled', cancelled_at = now(),"
            " cancelled_by = :by, cancel_reason = :reason, updated_at = now() WHERE id = :p"
        ),
        {"by": actor.user_id, "reason": reason.strip(), "p": po_id},
    )
    for line in lines:
        if line["project_line_id"]:
            record_quantity(
                db,
                org_id=actor.org_id,
                project_line_id=uuid.UUID(str(line["project_line_id"])),
                kind="cancelled",
                qty=line["quantity"],
                source_module=MODULE,
                source_event_id=f"po:{po_id}:{line['line_ref']}:cancelled",
            )
    if row.approval_id:
        from app.modules.quotations.public import withdraw_award

        withdraw_award(
            db,
            org_id=actor.org_id,
            approval_id=uuid.UUID(str(row.approval_id)),
            by=actor.user_id,
            reason=f"purchase order {row.number} cancelled: {reason.strip()}",
        )
    record(
        db,
        org_id=actor.org_id,
        action="purchase_orders.cancelled",
        actor_user_id=actor.user_id,
        subject_type="purchase_order",
        subject_id=str(po_id),
        data={"number": row.number, "reason": reason.strip()},
    )
    publish(
        db,
        module=MODULE,
        org_id=actor.org_id,
        event_type="purchase_orders.po_cancelled",
        version=1,
        payload={
            "po_id": str(po_id),
            "number": row.number,
            "version": row.version,
            "vendor_org_id": str(row.vendor_org_id),
            "reason": reason.strip(),
            # Bulk Orders gives the quantity back to the site that called it off.
            "call_off_id": str(row.call_off_id) if row.call_off_id else None,
        },
    )
    return _view(_row(db, po_id), lines)


def _closer(db: Session, org_id: uuid.UUID) -> str | None:
    """Whose decision closing an order is (founder, PO-2): the Project Manager where the
    company's business is carrying out projects (EPC, civil, general contractor), the
    Procurement Manager in a materials or manufacturing business. None: the company has not
    said what it is, so either may."""
    model = business_model(db, org_id)
    if model is None:
        return None
    return "procurement_manager" if model == "manufacturer" else "project_manager"


CLOSERS = {"project_manager": "Project Manager", "procurement_manager": "Procurement Manager"}


def close(
    db: Session, actor: Principal, po_id: uuid.UUID, *, reason: str | None = None
) -> dict[str, Any]:
    """Finish a purchase order: everything on it has arrived and nothing more is expected.

    Closing is final and changes no figure: the order still counts as committed, its goods
    stay received, and the vendor can still bill for them. Only its deliveries end.

    **On what** it may be closed is the founder's to settle. Until then only the case nobody
    can dispute is allowed: every line fully accepted by Receive Material. A company without
    that module has no record to go by, so the person closing writes the reason down. An order
    that arrived short stays open.
    """
    row = _po_or_refuse(db, actor, po_id)
    if CLOSE not in actor.permissions:
        raise Forbidden()
    who = _closer(db, actor.org_id)
    allowed = {SUPER_ADMIN, who} if who else {SUPER_ADMIN, *CLOSERS}
    if not allowed & set(user_roles(db, actor.user_id)):
        raise Forbidden(
            f"in your company the {CLOSERS[who]} closes a purchase order"
            if who
            else "the Project Manager or the Procurement Manager closes a purchase order"
        )
    row = _row(db, po_id, lock=True)
    if row.status not in OPEN_STATUSES:
        raise Conflict(f"a purchase order that is {row.status} cannot be closed")
    why = (reason or "").strip() or None
    received = receipt_status(db, actor, [po_id])
    if received is None:
        if why is None:
            raise Conflict(
                "nobody records deliveries in your company, so write why this order is finished"
            )
    elif received.get(str(po_id)) != "full":
        raise Conflict("a purchase order is closed once everything on it has been accepted")
    db.execute(
        text(
            "UPDATE purchase_orders SET status = 'closed', closed_at = now(), closed_by = :by,"
            " close_reason = :why, updated_at = now() WHERE id = :p"
        ),
        {"by": actor.user_id, "why": why, "p": po_id},
    )
    record(
        db,
        org_id=actor.org_id,
        action="purchase_orders.closed",
        actor_user_id=actor.user_id,
        subject_type="purchase_order",
        subject_id=str(po_id),
        data={"number": row.number, "reason": why},
    )
    publish(
        db,
        module=MODULE,
        org_id=actor.org_id,
        event_type="purchase_orders.po_closed",
        version=1,
        payload={
            "po_id": str(po_id),
            "number": row.number,
            "version": row.version,
            "vendor_org_id": str(row.vendor_org_id),
            "project_id": str(row.project_id),
        },
    )
    return get(db, actor, po_id)


# -- the vendor's side ------------------------------------------------------------------------


def _vendor_or_refuse(actor: Principal) -> None:
    """Any user of the vendor organisation may act on its own orders.

    No separate vendor permission: the company-level permissions here are the buyer's, and
    a vendor's own roles are seeded by the access platform, which this module may not
    write to. The same arrangement as submitting a quote, which is the larger commitment.
    """
    if actor.org_kind is not OrgKind.VENDOR:
        raise Forbidden()


def for_vendor(db: Session, actor: Principal) -> list[dict[str, Any]]:
    """Vendor tenant context: this vendor's own purchase orders, with their lines. No other
    vendor's order is ever returned."""
    _vendor_or_refuse(actor)
    found = db.execute(text("SELECT * FROM purchase_orders_for_vendor()")).mappings()
    orders = [dict(r) for r in found]
    lines: dict[str, list[dict[str, Any]]] = {}
    for line in db.execute(text("SELECT * FROM purchase_order_lines_for_vendor()")).mappings():
        row = dict(line)
        row["quantity"] = str(row["quantity"])
        lines.setdefault(str(row.pop("po_id")), []).append(row)
    extras = {
        str(r.id): r for r in db.execute(text("SELECT * FROM purchase_order_extras_for_vendor()"))
    }
    for order in orders:
        order["lines"] = lines.get(str(order["id"]), [])
        order["terms"] = extras[str(order["id"])].terms
        order["dispatch_vehicle"] = extras[str(order["id"])].dispatch_vehicle
    return orders


def vendor_view(db: Session, actor: Principal, po_id: uuid.UUID) -> dict[str, Any]:
    """Contract X3: one of this vendor's orders. 404 for anyone else's, never 403."""
    found = next((o for o in for_vendor(db, actor) if str(o["id"]) == str(po_id)), None)
    if found is None:
        raise NotFound()
    return found


def acknowledge(db: Session, actor: Principal, po_id: uuid.UUID) -> dict[str, Any]:
    """Contract X4, BR-402: the vendor confirms the order.

    The company's "awaiting acknowledgement" count falls, the timestamp is kept, and the
    SQL function publishes `purchase_orders.po_acknowledged` into the **buying company's**
    stream in the same transaction (migration 0002). The notice itself is written by this
    module's own relay handler, which the relay runs in the buyer's context — a vendor
    session never touches the buyer's notifications. The one guarded way an event can
    cross tenants is `outbox_publish_on_behalf`, which only a `SECURITY DEFINER` function
    may call; see core migration 0003 for why.
    """
    _vendor_or_refuse(actor)
    order = vendor_view(db, actor, po_id)
    moved = db.scalar(
        text("SELECT purchase_order_acknowledge(:p, :u)"), {"p": po_id, "u": actor.user_id}
    )
    if not moved:
        raise Conflict(f"a purchase order that is {order['status']} cannot be acknowledged")
    return vendor_view(db, actor, po_id)


def record_dispatch(
    db: Session,
    actor: Principal,
    po_id: uuid.UUID,
    *,
    dispatched_on: dt.date,
    reference: str,
    vehicle: str | None = None,
) -> dict[str, Any]:
    """Contract X4: the vendor's dispatch details - the date and the LR or docket number.

    This is what the vendor says it sent, not a receipt. The goods receipt is the
    company's own record and is Aarya's half of the screen.
    """
    _vendor_or_refuse(actor)
    order = vendor_view(db, actor, po_id)
    if not reference.strip():
        raise Conflict("dispatch details carry an LR or docket number")
    if dispatched_on > dt.date.today():
        raise Conflict("a dispatch date cannot be in the future")
    moved = db.scalar(
        text("SELECT purchase_order_record_dispatch(:p, :on, :ref)"),
        {"p": po_id, "on": dispatched_on, "ref": reference.strip()},
    )
    if not moved:
        raise Conflict(f"a purchase order that is {order['status']} cannot be dispatched")
    if vehicle and vehicle.strip():
        db.execute(
            text("SELECT purchase_order_record_vehicle(:p, :v)"),
            {"p": po_id, "v": vehicle.strip()},
        )
    return vendor_view(db, actor, po_id)
