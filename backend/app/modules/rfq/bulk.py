"""An RFQ for a bulk rate (prototype screen "bulk": "Create bulk RFQ").

Several vendors are asked for one rate on a large quantity that sites call off until a date.
There is no requisition behind it, because no single site is buying: the contract's own
quantity, validity and site allocations take its place, checked by Bulk Orders' rules. After
that it is an RFQ like any other, and its approved award becomes a bulk order.

Bulk Orders is an optional module this one may not import. The composition root
(`app.main.wire_rfq`) registers `desk(db, actor, fields)`, which checks and returns the
contract, or returns None for a company without a Bulk Orders licence.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import Conflict
from app.core.principal import Principal
from app.platform.projects.public import require_visible

BulkDesk = Callable[[Session, Principal, dict[str, Any]], dict[str, Any] | None]

_desk: BulkDesk | None = None


def register_bulk_desk(desk: BulkDesk | None) -> None:
    global _desk
    _desk = desk


def contract(
    db: Session,
    actor: Principal,
    *,
    project_id: uuid.UUID,
    quotation_deadline: dt.date | None,
    **fields: Any,
) -> dict[str, Any]:
    require_visible(db, actor, project_id)
    found = (
        None if _desk is None else _desk(db, actor, {**fields, "reference_project_id": project_id})
    )
    if found is None:
        raise Conflict("your company does not have Bulk Orders & Call-offs")
    if quotation_deadline is not None and quotation_deadline >= fields["valid_till"]:
        raise Conflict("the bulk rate must hold beyond the quotation deadline")
    return found


def for_vendors(spec: dict[str, Any], terms: str | None) -> str:
    """What the vendors are told they are quoting for. The sites are the company's own."""
    valid = dt.date.fromisoformat(spec["valid_till"])
    text = (
        f"Bulk rate contract: one rate for the whole quantity, valid until {valid:%d %b %Y}."
        " Deliveries are called off by our sites as they need them, not all at once."
        f" Smallest call-off: {spec['min_call_off_qty']} {spec['uom']}."
    )
    if spec["call_off_notice_days"]:
        text += f" Notice before each delivery: {spec['call_off_notice_days']} days."
    text += " Quote freight and other charges for the whole quantity."
    return "\n".join(t for t in (text, spec.get("terms"), terms) if t)[:4000]
