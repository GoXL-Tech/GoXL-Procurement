"""The bulk order an approved award makes.

The prototype offers two ways to a bulk order: place it directly with a known vendor, or ask
several vendors for a bulk rate first. The second is an RFQ like any other - vendors quote,
the statement ranks them, an award goes up the order approval ladder - and ends here instead
of in a purchase order.

- `prepare` checks the contract when the RFQ is made, by the same rules as a direct order.
- `create_from_award` writes the order once the award is approved. It was approved at its
  whole value, so it is **active at once** and does not go up the ladder a second time.
- The quoted freight and other charges are for the whole quantity; a call-off carries its
  share per unit, to the nearest paisa.
- Between the RFQ and the award a project's approved quantity may have been used up. The
  order is still good; a site whose quantity no longer fits is left unassigned and the buyer
  is told, because assigning it is a decision (screen "Assign / change site quantities").
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict
from app.core.money import to_paise
from app.core.principal import OrgKind, Principal
from app.modules.bulk_orders import service
from app.platform.identity.public import user_status
from app.platform.notifications.public import notify


def prepare(db: Session, actor: Principal, fields: dict[str, Any]) -> dict[str, Any]:
    """The checked contract of a bulk RFQ, as plain JSON to be kept with it."""
    try:
        contract = service.check_contract(db, actor, fields)
    except service.InvalidBulkOrder as exc:
        raise Conflict(str(exc)) from exc
    allocations = [
        {
            **a,
            "project_id": str(a["project_id"]),
            "quantity": str(a["quantity"]),
        }
        for a in contract["allocations"]
    ]
    return {
        **contract,
        "item_id": str(contract["item_id"]),
        "reference_project_id": str(contract["reference_project_id"]),
        "quantity": str(contract["quantity"]),
        "valid_till": contract["valid_till"].isoformat(),
        "min_call_off_qty": str(contract["min_call_off_qty"]),
        "allocations": allocations,
    }


def create_from_award(db: Session, org_id: uuid.UUID, award: dict[str, Any]) -> dict[str, Any]:
    """Make the order. The caller has checked the vendor. One order per approval: called
    again for the same award it returns the first one."""
    found = db.execute(
        text("SELECT id, number FROM bulk_orders WHERE award_approval_id = :a"),
        {"a": award["approval_id"]},
    ).one_or_none()
    if found is not None:
        return {"id": str(found.id), "number": found.number}
    spec = award["contract"]
    valid_till = date.fromisoformat(spec["valid_till"])
    if valid_till <= service.today():
        raise Conflict(f"the bulk contract was to hold until {valid_till:%d %b %Y}, which is over")
    if award["gst_bp"] > 2800:
        raise Conflict("the quoted GST is above 28%, which a bulk order cannot carry")
    if award["credit_days"] > 365:
        raise Conflict("the quoted credit is above 365 days, which a bulk order cannot carry")
    if award["rate_paise"] <= 0:
        raise Conflict("a bulk order needs a rate above zero")
    quantity = Decimal(str(award["quantity"]))
    allocations, dropped = _still_fit(db, spec["allocations"])
    actor = Principal(user_id=award["awarded_by"], org_id=org_id, org_kind=OrgKind.BUYER)
    order_id, number = service.insert_order(
        db,
        actor,
        {**spec, "quantity": quantity, "valid_till": valid_till, "allocations": allocations},
        {
            "vendor_org_id": award["vendor_org_id"],
            "rate_paise": award["rate_paise"],
            "gst_bp": award["gst_bp"],
            "freight_per_unit_paise": to_paise(Decimal(award["charges_paise"]) / quantity),
            "advance_bp": award["advance_bp"],
            "credit_days": award["credit_days"],
            "rfq_id": award["rfq_id"],
            "rfq_number": award["rfq_number"],
            "award_approval_id": award["approval_id"],
        },
        status="active",
    )
    service._audit(
        db,
        actor,
        "order_placed",
        "bulk_order",
        order_id,
        number=number,
        quantity=quantity,
        rate_paise=award["rate_paise"],
        sites=len(allocations),
        rfq=award["rfq_number"],
        approval="approved with the award",
    )
    _tell(db, org_id, award, order_id, number, dropped)
    return {"id": str(order_id), "number": number}


def _still_fit(
    db: Session, allocations: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[str]]:
    kept: list[dict[str, Any]] = []
    dropped: list[str] = []
    for a in allocations:
        one = {**a, "project_id": uuid.UUID(a["project_id"]), "quantity": Decimal(a["quantity"])}
        try:
            service._check_approved(db, [*kept, one], [])
        except service.InvalidBulkOrder:
            dropped.append(a["site_name"])
        else:
            kept.append(one)
    return kept, dropped


def _tell(
    db: Session,
    org_id: uuid.UUID,
    award: dict[str, Any],
    order_id: uuid.UUID,
    number: str,
    dropped: list[str],
) -> None:
    if user_status(db, award["awarded_by"]) != "active":
        return
    body = "The award was approved. Sites can now call off what they need."
    if dropped:
        body += (
            f" No quantity was assigned to {', '.join(dropped)}: the project's approved"
            " quantity is no longer free. Assign it again on the bulk order."
        )
    notify(
        db,
        org_id=org_id,
        recipient_user_id=award["awarded_by"],
        source_module=service.MODULE,
        event_type="bulk_order_from_award",
        kind="action" if dropped else "info",
        title=f"Bulk order {number} made for {award['rfq_number']}",
        body=body[:2000],
        subject_type="bulk_order",
        subject_id=str(order_id),
        link_path="/bulk-orders",
        dedupe_key=f"bulk_order_from_award:{order_id}",
    )
