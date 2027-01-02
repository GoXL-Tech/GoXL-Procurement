"""Service / work orders and RA bills, part 1 (reference prototype: Service Orders screen).

Order:  draft -> pending_approval (order approval ladder) -> approved -> released (by the
        company) -> acknowledged (by the vendor) -> in_progress (first RA bill) -> completed.
        A draft, rejected or approved order can be cancelled. Part 2 closes an order once
        every bill and the retention are paid.
RA bill: submitted (vendor in the portal, or the company) -> certified (measurement checked;
        the certifier may correct quantities) -> approved (Project Manager). Either step can
        reject it with a reason; the vendor then submits a new bill. Part 2 continues with
        the vendor invoice, finance approval and payment.

Money (prototype): work value = qty x rate per line; GST, TDS and retention are percentages
of the work value; net payable = work value + GST - TDS - retention. All in paise.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.events import publish
from app.core.principal import Principal
from app.modules.service_orders import equipment, ports, standards
from app.modules.services.public import get_item, project_line_id, record_awarded_quantity
from app.modules.vendors.public import party_refs
from app.platform.audit.public import record
from app.platform.projects.public import get as get_project
from app.platform.projects.public import projects_of, sees_every_project
from app.platform.workflow import public as workflow

MODULE = "service_orders"
CAPABILITY = "service_orders.orders"
MAX_LINES = 50
QTY_PLACES = Decimal("0.001")
CANCELLABLE = ("draft", "pending_approval", "approved", "rejected")
BILLABLE = ("released", "acknowledged", "in_progress")


class InvalidOrder(ValueError):
    pass


def _qty(value: Any) -> Decimal:
    try:
        q = Decimal(str(value)).quantize(QTY_PLACES)
    except (InvalidOperation, ValueError) as exc:
        raise InvalidOrder(f"unreadable quantity {value!r}") from exc
    return q


def _pct(amount: int, bp: int) -> int:
    return int((Decimal(amount) * bp / 10000).to_integral_value(rounding=ROUND_HALF_UP))


def _line_amount(qty: Decimal, rate_paise: int) -> int:
    return int((qty * rate_paise).to_integral_value(rounding=ROUND_HALF_UP))


def money(taxable: int, order: Any) -> dict[str, int]:
    gst = _pct(taxable, order.gst_bp)
    tds = _pct(taxable, order.tds_bp)
    ret = _pct(taxable, order.retention_bp)
    return {
        "taxable_paise": taxable,
        "gst_paise": gst,
        "tds_paise": tds,
        "retention_paise": ret,
        "net_paise": taxable + gst - tds - ret,
    }


# What each record is called in the history log.
_REFERENCE = {
    "service_order": "SELECT order_no FROM service_orders WHERE id = :i",
    "ra_bill": "SELECT o.order_no || ' / bill ' || b.bill_no FROM ra_bills b"
    " JOIN service_orders o ON o.id = b.order_id WHERE b.id = :i",
}


def _audit(
    db: Session, org_id: uuid.UUID, actor: uuid.UUID, action: str, kind: str, sid: Any, **data: Any
) -> None:
    record(
        db,
        org_id=org_id,
        action=f"service_orders.{action}",
        actor_user_id=actor,
        actor_org_id=org_id,
        subject_type=kind,
        subject_id=str(sid),
        data={
            "ref": db.scalar(text(_REFERENCE[kind]), {"i": sid}) if kind in _REFERENCE else None,
            **{
                k: str(v) if isinstance(v, uuid.UUID | Decimal | date) else v
                for k, v in data.items()
            },
        },
    )


# -- orders ----------------------------------------------------------------------------------

ORDER_COLUMNS = (
    "id, org_id, order_no, vendor_org_id, project_id, site, title, scope, gst_bp, tds_bp,"
    " tds_section, retention_bp, pay_days, start_date, end_date, terms, value_paise, status,"
    " approval_request_id, created_by, created_at, released_by, released_at,"
    " acknowledged_by, acknowledged_at, completed_by, completed_at, updated_at,"
    " retention_paise, retention_request_id, retention_payment_id, retention_released_at,"
    " closed_at, award_approval_id, source_reference, work_type,"
    " requisition_id, acknowledged_for_vendor, acknowledged_note"
)


def _order(db: Session, order_id: uuid.UUID, *, lock: bool = False) -> Any:
    row = db.execute(
        text(
            f"SELECT {ORDER_COLUMNS} FROM service_orders WHERE id = :id"  # noqa: S608
            + (" FOR UPDATE" if lock else "")
        ),
        {"id": order_id},
    ).first()
    if row is None:
        raise NotAvailable()
    return row


def _check_lines(db: Session, lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not 1 <= len(lines) <= MAX_LINES:
        raise InvalidOrder(f"give 1 to {MAX_LINES} service lines")
    out = []
    seen: set[str] = set()
    for n, line in enumerate(lines, start=1):
        item_id = str(line["item_id"])
        if item_id in seen:
            raise InvalidOrder("the same service is listed twice")
        seen.add(item_id)
        try:
            item = get_item(db, uuid.UUID(item_id))
        except (LookupError, ValueError) as exc:
            raise InvalidOrder(f"line {n}: not a service of your company's Service Master") from exc
        if item["status"] != "active":
            raise InvalidOrder(f"line {n}: the service {item['service_code']} is switched off")
        qty = _qty(line["qty"])
        rate = int(line["rate_paise"])
        if qty <= 0 or rate <= 0:
            raise InvalidOrder(f"line {n}: quantity and rate must be more than zero")
        out.append(
            {
                "line_no": n,
                "item_id": uuid.UUID(item_id),
                "service_code": item["service_code"],
                "title": item["title"],
                "unit": item["unit"],
                "sac_code": item["sac_code"],
                "qty": qty,
                "rate_paise": rate,
            }
        )
    return out


def _write_lines(
    db: Session, org_id: uuid.UUID, order_id: uuid.UUID, lines: list[dict[str, Any]]
) -> int:
    db.execute(text("DELETE FROM service_order_lines WHERE order_id = :o"), {"o": order_id})
    total = 0
    for line in lines:
        db.execute(
            text(
                "INSERT INTO service_order_lines (id, org_id, order_id, line_no, item_id,"
                " service_code, title, unit, sac_code, qty, rate_paise) VALUES (:id, :org, :o,"
                " :n, :item, :code, :title, :unit, :sac, :qty, :rate)"
            ),
            {
                "id": uuid.uuid4(),
                "org": org_id,
                "o": order_id,
                "n": line["line_no"],
                "item": line["item_id"],
                "code": line["service_code"],
                "title": line["title"],
                "unit": line["unit"],
                "sac": line["sac_code"],
                "qty": line["qty"],
                "rate": line["rate_paise"],
            },
        )
        total += _line_amount(line["qty"], line["rate_paise"])
    return total


def _tds(fields: dict[str, Any]) -> None:
    """TDS is one of the prototype's choices (S1): the choice sets the rate; a rate given
    alone sets the choice that has it (none if no choice has that rate)."""
    section = fields.get("tds_section")
    if section is not None:
        if section not in standards.TDS_CHOICES:
            raise InvalidOrder(f"unknown TDS choice {section!r}")
        rate = standards.TDS_CHOICES[section][0]
        if fields.get("tds_bp") not in (None, rate):
            raise InvalidOrder(f"TDS choice {section} is {rate / 100:g}%")
        fields["tds_bp"] = rate
    elif fields.get("tds_bp") is not None:
        fields["tds_section"] = standards.section_for(fields["tds_bp"])


def _check_terms(fields: dict[str, Any]) -> None:
    for key, top in (("gst_bp", 2800), ("tds_bp", 3000), ("retention_bp", 2500)):
        if key in fields and not 0 <= int(fields[key]) <= top:
            raise InvalidOrder(f"{key} must be between 0 and {top}")
    s, e = fields.get("start_date"), fields.get("end_date")
    if s and e and e < s:
        raise InvalidOrder("the end date is before the start date")


def _check_project(db: Session, project_id: uuid.UUID | None) -> None:
    """An order may name a project only if it is one of this company's, and not closed."""
    if project_id is None:
        return
    project = get_project(db, project_id)
    if project is None:
        raise InvalidOrder("unknown project")
    if project.status == "closed":
        raise InvalidOrder("the project is closed")


def _next_no(db: Session, org_id: uuid.UUID) -> str:
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"so:{org_id}"})
    year = date.today().year
    seq = 1 + int(
        db.scalar(
            text("SELECT count(*) FROM service_orders WHERE order_no LIKE :p"),
            {"p": f"SO-{year}-%"},
        )
        or 0
    )
    return f"SO-{year}-{seq:04d}"


def create_order(
    db: Session,
    actor: Principal,
    *,
    vendor_org_id: uuid.UUID,
    lines: list[dict[str, Any]],
    requisition_id: uuid.UUID | None = None,
    **fields: Any,
) -> dict[str, Any]:
    """A draft order directly to an approved vendor (an awarded one: `awards.py`), on its
    own or for an approved service requisition that was not sent out for quotations."""
    ref = party_refs(db, actor.org_id, [vendor_org_id]).get(vendor_org_id)
    if ref is None:
        raise NotAvailable()
    if ref.status != "approved":
        raise Conflict("service orders can be given only to vendors your company has approved")
    std = standards.get(db)
    if std and fields.get("tds_bp") is None and fields.get("tds_section") is None:
        fields["tds_section"] = std["tds_section"]
    if std and fields.get("retention_bp") is None:
        fields["retention_bp"] = std["retention_bp"]
    _tds(fields)
    _check_terms(fields)
    asked = ports.requisition(db, actor, requisition_id) if requisition_id else None
    if asked is not None:
        fields["project_id"] = uuid.UUID(asked["project_id"])
        if db.scalar(
            text(
                "SELECT 1 FROM service_orders WHERE requisition_id = :r"
                " AND status NOT IN ('cancelled', 'rejected')"
            ),
            {"r": requisition_id},
        ):
            raise Conflict("this requisition already has a service order")
    _check_project(db, fields.get("project_id"))
    checked = _check_lines(db, lines)
    order_no = _next_no(db, actor.org_id)
    order_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO service_orders (id, org_id, order_no, vendor_org_id, project_id, site,"
            " title, scope, gst_bp, tds_bp, tds_section, retention_bp, pay_days, start_date,"
            " end_date, terms, created_by, work_type, requisition_id, source_reference)"
            " VALUES (:id, :o, :no, :v, :p, :site, :title, :scope, :gst, :tds, :sec, :ret, :days,"
            " :sd, :ed, :terms, :u, :wt, :req, :ref)"
        ),
        {
            "id": order_id,
            "o": actor.org_id,
            "no": order_no,
            "v": vendor_org_id,
            "p": fields.get("project_id"),
            "site": fields.get("site"),
            "title": fields["title"].strip(),
            "scope": fields.get("scope"),
            "gst": fields.get("gst_bp", 1800),
            "tds": fields.get("tds_bp") or 0,
            "sec": fields.get("tds_section") if fields.get("tds_bp") is not None else "none",
            "ret": fields.get("retention_bp") or 0,
            "days": fields.get("pay_days", 30),
            "sd": fields.get("start_date"),
            "ed": fields.get("end_date"),
            "terms": fields.get("terms"),
            "u": actor.user_id,
            "wt": fields.get("work_type"),
            "req": requisition_id,
            "ref": asked["number"] if asked else None,
        },
    )
    value = _write_lines(db, actor.org_id, order_id, checked)
    db.execute(
        text("UPDATE service_orders SET value_paise = :v WHERE id = :id"),
        {"v": value, "id": order_id},
    )
    _audit(
        db,
        actor.org_id,
        actor.user_id,
        "order_created",
        "service_order",
        order_id,
        vendor_org_id=vendor_org_id,
        value_paise=value,
    )
    return order_view(db, order_id)


EDITABLE = (
    "title",
    "scope",
    "site",
    "project_id",
    "gst_bp",
    "tds_bp",
    "tds_section",
    "retention_bp",
    "pay_days",
    "start_date",
    "end_date",
    "terms",
    "work_type",
)


def update_draft(
    db: Session, actor: Principal, order_id: uuid.UUID, changes: dict[str, Any]
) -> dict[str, Any]:
    order = _order(db, order_id, lock=True)
    if order.status not in ("draft", "rejected"):
        raise Conflict("only a draft (or a rejected order) can be changed")
    lines = changes.pop("lines", None)
    unknown = set(changes) - set(EDITABLE)
    if unknown:
        raise InvalidOrder(f"fields not editable: {sorted(unknown)}")
    if "tds_section" in changes or "tds_bp" in changes:
        _tds(changes)
    _check_terms({**order._asdict(), **changes})
    if "project_id" in changes:
        _check_project(db, changes["project_id"])
    if changes:
        sets = ", ".join(f"{k} = :{k}" for k in changes)
        db.execute(
            text(f"UPDATE service_orders SET {sets}, updated_at = now() WHERE id = :id"),  # noqa: S608
            {**changes, "id": order_id},
        )
    if lines is not None:
        value = _write_lines(db, actor.org_id, order_id, _check_lines(db, lines))
        db.execute(
            text("UPDATE service_orders SET value_paise = :v WHERE id = :id"),
            {"v": value, "id": order_id},
        )
    if order.status == "rejected":
        db.execute(
            text("UPDATE service_orders SET status = 'draft' WHERE id = :id"), {"id": order_id}
        )
    _audit(
        db,
        actor.org_id,
        actor.user_id,
        "order_changed",
        "service_order",
        order_id,
        fields=sorted([*changes, *(["lines"] if lines is not None else [])]),
    )
    return order_view(db, order_id)


def _sync(db: Session, order: Any) -> str:
    """Bring a waiting order in line with its approval request."""
    if order.status != "pending_approval":
        return str(order.status)
    req = workflow.for_subject(
        db, owner_module=MODULE, subject_type="service_order", subject_id=str(order.id)
    )
    if req is None:
        return str(order.status)
    status = {
        "approved": "approved",
        "rejected": "rejected",
        "withdrawn": "draft",
        "clarification": "rejected",
    }.get(req["status"], "pending_approval")
    if status != order.status:
        db.execute(
            text("UPDATE service_orders SET status = :s, updated_at = now() WHERE id = :id"),
            {"s": status, "id": order.id},
        )
    return status


def submit(db: Session, actor: Principal, order_id: uuid.UUID) -> dict[str, Any]:
    """Send the order to the order approval ladder (by its value, excluding GST)."""
    order = _order(db, order_id, lock=True)
    if order.status != "draft":
        raise Conflict(f"only a draft can be sent for approval (this one is {order.status})")
    ref = party_refs(db, actor.org_id, [order.vendor_org_id]).get(order.vendor_org_id)
    if ref is None or ref.status != "approved":
        raise Conflict("the vendor is no longer approved by your company")
    existing = workflow.for_subject(
        db, owner_module=MODULE, subject_type="service_order", subject_id=str(order_id)
    )
    if existing is not None and existing["status"] in ("clarification", "rejected"):
        req = workflow.resubmit(db, actor, existing["id"], amount_paise=order.value_paise)
    else:
        req = workflow.start(
            db,
            actor,
            ladder="order",
            owner_module=MODULE,
            subject_type="service_order",
            subject_id=str(order_id),
            amount_paise=order.value_paise,
            project_id=order.project_id,
            title=f"{order.order_no} {order.title} - {ref.name}",
        )
    status = "approved" if req["status"] == "approved" else "pending_approval"
    db.execute(
        text(
            "UPDATE service_orders SET status = :s, approval_request_id = :r, updated_at = now()"
            " WHERE id = :id"
        ),
        {"s": status, "r": req["id"], "id": order_id},
    )
    _audit(db, actor.org_id, actor.user_id, "order_submitted", "service_order", order_id)
    return order_view(db, order_id)


def release(db: Session, actor: Principal, order_id: uuid.UUID) -> dict[str, Any]:
    """Issue the approved order to the vendor. Its lines are fixed from now on."""
    order = _order(db, order_id, lock=True)
    status = _sync(db, order)
    if status != "approved":
        raise Conflict(f"only an approved order can be released (this one is {status})")
    std = standards.get(db)
    if std is None:
        # Founder, S1 / S2: the company sets its standard TDS and retention first.
        raise Conflict("set the company's standard TDS and retention before releasing orders")
    ref = party_refs(db, actor.org_id, [order.vendor_org_id]).get(order.vendor_org_id)
    if ref is None or ref.status != "approved":
        # Founder, PO-3: nothing may be issued to a vendor who is not approved.
        raise Conflict("the vendor is not approved by your company at the moment")
    if order.award_approval_id is not None and order.tds_section is None:
        # Made from an award before the company had set its standard: it takes it now.
        db.execute(
            text(
                "UPDATE service_orders SET tds_section = :s, tds_bp = :t, retention_bp = :r"
                " WHERE id = :id"
            ),
            {
                "s": std["tds_section"],
                "t": std["tds_bp"],
                "r": std["retention_bp"],
                "id": order_id,
            },
        )
        order = _order(db, order_id)
    if order.tds_section is None:
        raise Conflict("choose this order's TDS (section and rate) before releasing it")
    _issue(db, actor.org_id, actor.user_id, order)
    return order_view(db, order_id)


def _issue(db: Session, org_id: uuid.UUID, user_id: uuid.UUID, order: Any) -> None:
    order_id = order.id
    db.execute(
        text(
            "UPDATE service_orders SET status = 'released', released_by = :u,"
            " released_at = now(), updated_at = now() WHERE id = :id"
        ),
        {"u": user_id, "id": order_id},
    )
    for line in _lines(db, order_id):
        if line["item_id"] is None:
            continue  # awarded work that names no service of Service Master
        _record_awarded(db, org_id, order, line)
        publish(
            db,
            org_id=org_id,
            module=MODULE,
            event_type="service_orders.quantity_ordered",
            version=1,
            payload={
                "order_id": str(order_id),
                "order_no": order.order_no,
                "project_id": str(order.project_id) if order.project_id else None,
                "item_id": str(line["item_id"]),
                "qty": str(line["qty"]),
                "rate_paise": line["rate_paise"],
            },
        )
    publish(
        db,
        org_id=org_id,
        module=MODULE,
        event_type="service_orders.order_released",
        version=1,
        payload={
            "order_id": str(order_id),
            "order_no": order.order_no,
            "title": order.title,
            "vendor_org_id": str(order.vendor_org_id),
        },
    )
    _audit(db, org_id, user_id, "order_released", "service_order", order_id)


def _record_awarded(db: Session, org_id: uuid.UUID, order: Any, line: dict[str, Any]) -> None:
    """Service Master's "Awarded" for this service on the order's project (Savitri's
    quantity ledger). Counted once per order line, in the release's own transaction. A
    service that is not on the project's list, or an order with no project, counts nowhere."""
    if order.project_id is None:
        return
    try:
        line_id = project_line_id(db, order.project_id, uuid.UUID(str(line["item_id"])))
    except LookupError:
        return
    record_awarded_quantity(
        db,
        org_id=org_id,
        project_line_id=line_id,
        kind="awarded",
        qty=line["qty"],
        source_module=MODULE,
        source_event_id=f"service_order:{order.id}:line:{line['line_no']}",
    )


def cancel(db: Session, actor: Principal, order_id: uuid.UUID, reason: str) -> dict[str, Any]:
    order = _order(db, order_id, lock=True)
    status = _sync(db, order)
    if status not in CANCELLABLE:
        raise Conflict("a released order cannot be cancelled here")
    if not (reason or "").strip():
        raise InvalidOrder("give the reason")
    req = workflow.for_subject(
        db, owner_module=MODULE, subject_type="service_order", subject_id=str(order_id)
    )
    if req is not None and req["status"] in ("pending", "clarification"):
        workflow.withdraw(db, actor, req["id"], reason=reason)
    db.execute(
        text("UPDATE service_orders SET status = 'cancelled', updated_at = now() WHERE id = :id"),
        {"id": order_id},
    )
    _audit(
        db, actor.org_id, actor.user_id, "order_cancelled", "service_order", order_id, reason=reason
    )
    if order.award_approval_id is not None:
        # The award no longer stands: Quotations lets the work be awarded again.
        publish(
            db,
            org_id=actor.org_id,
            module=MODULE,
            event_type="service_orders.order_cancelled",
            version=1,
            payload={
                "order_id": str(order_id),
                "order_no": order.order_no,
                "award_approval_id": str(order.award_approval_id),
                "cancelled_by": str(actor.user_id),
            },
        )
    return order_view(db, order_id)


def acknowledge(
    db: Session, org_id: uuid.UUID, vendor_user: uuid.UUID, order_id: uuid.UUID
) -> None:
    """The vendor accepts the released order (runs in the company's context)."""
    order = _order(db, order_id, lock=True)
    if order.status != "released":
        if order.acknowledged_for_vendor:
            raise Conflict("the company has already recorded that you accepted this order")
        raise Conflict(f"only a released order can be acknowledged (this one is {order.status})")
    db.execute(
        text(
            "UPDATE service_orders SET status = 'acknowledged', acknowledged_by = :u,"
            " acknowledged_at = now(), updated_at = now() WHERE id = :id"
        ),
        {"u": vendor_user, "id": order_id},
    )
    _audit(db, org_id, vendor_user, "order_acknowledged", "service_order", order_id)


def accept_for_vendor(
    db: Session, actor: Principal, order_id: uuid.UUID, note: str | None = None
) -> dict[str, Any]:
    """The company writes down that the contractor accepted the released order outside the
    portal (telephone, e-mail, in person). The order then counts as accepted, so its work
    can be received at site, and it shows that the company recorded it, who and when."""
    order = _order(db, order_id, lock=True)
    if order.status != "released":
        raise Conflict(
            "only a released order can be accepted"
            + (
                "; the contractor has already accepted it"
                if order.status in ("acknowledged", "in_progress", "completed", "closed")
                else f" (this one is {order.status})"
            )
        )
    said = (note or "").strip() or None
    db.execute(
        text(
            "UPDATE service_orders SET status = 'acknowledged', acknowledged_by = :u,"
            " acknowledged_at = now(), acknowledged_for_vendor = true,"
            " acknowledged_note = :n, updated_at = now() WHERE id = :id"
        ),
        {"u": actor.user_id, "n": said, "id": order_id},
    )
    _audit(
        db,
        actor.org_id,
        actor.user_id,
        "order_accepted_for_vendor",
        "service_order",
        order_id,
        note="Recorded for the contractor: accepted" + (f". {said}" if said else ""),
    )
    return order_view(db, order_id)


def mark_completed(db: Session, actor: Principal, order_id: uuid.UUID) -> dict[str, Any]:
    order = _order(db, order_id, lock=True)
    if order.status not in ("acknowledged", "in_progress"):
        raise Conflict("only an order the vendor has acknowledged can be completed")
    db.execute(
        text(
            "UPDATE service_orders SET status = 'completed', completed_by = :u,"
            " completed_at = now(), updated_at = now() WHERE id = :id"
        ),
        {"u": actor.user_id, "id": order_id},
    )
    _audit(db, actor.org_id, actor.user_id, "order_completed", "service_order", order_id)
    from app.modules.service_orders.finance import after_completion

    after_completion(db, actor, order_id)
    return order_view(db, order_id)


# -- RA bills --------------------------------------------------------------------------------

BILL_COLUMNS = (
    "id, order_id, bill_no, bill_date, submitted_by, submitted_by_vendor, note, status,"
    " taxable_paise, gst_paise, tds_paise, retention_paise, net_paise, certified_by,"
    " certified_at, certify_note, measurement_corrected, approved_by, approved_at,"
    " rejected_by, rejected_at, reject_reason, created_at, updated_at, invoice_no,"
    " invoice_date, invoice_taxable_paise, invoice_gst_paise, invoiced_by, invoiced_by_vendor,"
    " invoiced_at, verified_by, verified_at, verify_note, checks_failed, finance_request_id,"
    " payment_id, paid_at, returned_reason, ledger_entry_ids"
)


def _lines(
    db: Session, order_id: uuid.UUID, exclude_bill: uuid.UUID | None = None
) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT l.id, l.line_no, l.item_id, l.service_code, l.title, l.unit, l.sac_code,"
            " l.qty, l.rate_paise, coalesce((SELECT sum(bl.qty) FROM ra_bill_lines bl"
            " JOIN ra_bills b ON b.id = bl.bill_id WHERE bl.order_line_id = l.id"
            " AND b.status <> 'rejected' AND (CAST(:ex AS uuid) IS NULL OR b.id <> :ex)), 0)"
            " AS billed FROM service_order_lines l WHERE l.order_id = :o ORDER BY l.line_no"
        ),
        {"o": order_id, "ex": exclude_bill},
    ).mappings()
    out = []
    for r in rows:
        line = dict(r)
        line["balance"] = line["qty"] - line["billed"]
        line["value_paise"] = _line_amount(line["qty"], line["rate_paise"])
        out.append(line)
    return out


def _bill_amounts(
    db: Session, order: Any, quantities: dict[str, Any], exclude_bill: uuid.UUID | None = None
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    lines = {str(line["id"]): line for line in _lines(db, order.id, exclude_bill)}
    chosen = []
    for line_id, raw in quantities.items():
        line = lines.get(str(line_id))
        if line is None:
            raise InvalidOrder("a bill line is not part of this order")
        qty = _qty(raw)
        if qty <= 0:
            continue
        if qty > line["balance"]:
            raise InvalidOrder(
                f"{line['service_code']}: {qty} {line['unit']} is more than the balance of"
                f" {line['balance']} {line['unit']}"
            )
        chosen.append(
            {
                "order_line_id": line["id"],
                "qty": qty,
                "amount_paise": _line_amount(qty, line["rate_paise"]),
            }
        )
    if not chosen:
        raise InvalidOrder("give the quantity done for at least one line")
    return chosen, money(sum(c["amount_paise"] for c in chosen), order)


def _write_bill_lines(
    db: Session, org_id: uuid.UUID, bill_id: uuid.UUID, chosen: list[dict[str, Any]]
) -> None:
    db.execute(text("DELETE FROM ra_bill_lines WHERE bill_id = :b"), {"b": bill_id})
    for c in chosen:
        db.execute(
            text(
                "INSERT INTO ra_bill_lines (bill_id, org_id, order_line_id, qty, amount_paise)"
                " VALUES (:b, :o, :l, :q, :a)"
            ),
            {
                "b": bill_id,
                "o": org_id,
                "l": c["order_line_id"],
                "q": c["qty"],
                "a": c["amount_paise"],
            },
        )


def submit_bill(
    db: Session,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    order_id: uuid.UUID,
    *,
    by_vendor: bool,
    bill_date: date,
    quantities: dict[str, Any],
    note: str | None,
) -> dict[str, Any]:
    """An RA bill for the quantity done so far (vendor in the portal, or the company)."""
    order = _order(db, order_id, lock=True)
    if order.status not in BILLABLE:
        raise Conflict(
            f"RA bills can be added only to a released order (this one is {order.status})"
        )
    if by_vendor and order.status == "released":
        raise Conflict("acknowledge the order before billing it")
    if bill_date > date.today():
        raise InvalidOrder("the bill date cannot be in the future")
    chosen, amounts = _bill_amounts(db, order, quantities)
    n = 1 + int(
        db.scalar(text("SELECT count(*) FROM ra_bills WHERE order_id = :o"), {"o": order_id}) or 0
    )
    bill_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO ra_bills (id, org_id, order_id, bill_no, bill_date, submitted_by,"
            " submitted_by_vendor, note, taxable_paise, gst_paise, tds_paise, retention_paise,"
            " net_paise) VALUES (:id, :o, :so, :no, :d, :u, :v, :n, :tx, :g, :t, :r, :net)"
        ),
        {
            "id": bill_id,
            "o": org_id,
            "so": order_id,
            "no": f"RA-{order.order_no[3:]}-{n}",
            "d": bill_date,
            "u": user_id,
            "v": by_vendor,
            "n": (note or "").strip()[:1000] or None,
            "tx": amounts["taxable_paise"],
            "g": amounts["gst_paise"],
            "t": amounts["tds_paise"],
            "r": amounts["retention_paise"],
            "net": amounts["net_paise"],
        },
    )
    _write_bill_lines(db, org_id, bill_id, chosen)
    db.execute(
        text(
            "UPDATE service_orders SET status = 'in_progress', updated_at = now()"
            " WHERE id = :id AND status IN ('released', 'acknowledged')"
        ),
        {"id": order_id},
    )
    _audit(
        db,
        org_id,
        user_id,
        "ra_bill_submitted",
        "ra_bill",
        bill_id,
        order_id=order_id,
        by_vendor=by_vendor,
        taxable_paise=amounts["taxable_paise"],
    )
    return bill_view(db, bill_id)


def _bill(db: Session, bill_id: uuid.UUID, *, lock: bool = False) -> Any:
    row = db.execute(
        text(
            f"SELECT {BILL_COLUMNS} FROM ra_bills WHERE id = :id"  # noqa: S608
            + (" FOR UPDATE" if lock else "")
        ),
        {"id": bill_id},
    ).first()
    if row is None:
        raise NotAvailable()
    return row


def certify(
    db: Session,
    actor: Principal,
    bill_id: uuid.UUID,
    *,
    note: str | None,
    quantities: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The measurement is checked on site. The certifier may correct the quantities; the
    amounts are then worked out again and the bill shows it was corrected."""
    bill = _bill(db, bill_id, lock=True)
    if bill.status != "submitted":
        raise Conflict(f"only a submitted bill can be certified (this one is {bill.status})")
    corrected = False
    if quantities:
        order = _order(db, bill.order_id)
        chosen, amounts = _bill_amounts(db, order, quantities, exclude_bill=bill_id)
        _write_bill_lines(db, actor.org_id, bill_id, chosen)
        db.execute(
            text(
                "UPDATE ra_bills SET taxable_paise = :tx, gst_paise = :g, tds_paise = :t,"
                " retention_paise = :r, net_paise = :net WHERE id = :id"
            ),
            {
                "tx": amounts["taxable_paise"],
                "g": amounts["gst_paise"],
                "t": amounts["tds_paise"],
                "r": amounts["retention_paise"],
                "net": amounts["net_paise"],
                "id": bill_id,
            },
        )
        corrected = True
    db.execute(
        text(
            "UPDATE ra_bills SET status = 'certified', certified_by = :u, certified_at = now(),"
            " certify_note = :n, measurement_corrected = :c, updated_at = now() WHERE id = :id"
        ),
        {
            "u": actor.user_id,
            "n": (note or "").strip()[:1000] or None,
            "c": corrected,
            "id": bill_id,
        },
    )
    _audit(
        db,
        actor.org_id,
        actor.user_id,
        "ra_bill_certified",
        "ra_bill",
        bill_id,
        corrected=corrected,
    )
    return bill_view(db, bill_id)


def approve_bill(db: Session, actor: Principal, bill_id: uuid.UUID) -> dict[str, Any]:
    bill = _bill(db, bill_id, lock=True)
    if bill.status != "certified":
        raise Conflict(f"only a certified bill can be approved (this one is {bill.status})")
    db.execute(
        text(
            "UPDATE ra_bills SET status = 'approved', approved_by = :u, approved_at = now(),"
            " updated_at = now() WHERE id = :id"
        ),
        {"u": actor.user_id, "id": bill_id},
    )
    _audit(db, actor.org_id, actor.user_id, "ra_bill_approved", "ra_bill", bill_id)
    return bill_view(db, bill_id)


def reject_bill(db: Session, actor: Principal, bill_id: uuid.UUID, reason: str) -> dict[str, Any]:
    """Sent back with a reason: its quantity is free again for a new bill."""
    if not (reason or "").strip():
        raise InvalidOrder("give the reason")
    bill = _bill(db, bill_id, lock=True)
    if bill.status not in ("submitted", "certified"):
        raise Conflict(f"a {bill.status} bill cannot be rejected")
    db.execute(
        text(
            "UPDATE ra_bills SET status = 'rejected', rejected_by = :u, rejected_at = now(),"
            " reject_reason = :r, updated_at = now() WHERE id = :id"
        ),
        {"u": actor.user_id, "r": reason.strip()[:1000], "id": bill_id},
    )
    _audit(db, actor.org_id, actor.user_id, "ra_bill_rejected", "ra_bill", bill_id, reason=reason)
    return bill_view(db, bill_id)


# -- reads -----------------------------------------------------------------------------------


def bill_view(db: Session, bill_id: uuid.UUID) -> dict[str, Any]:
    out = dict(_bill(db, bill_id)._asdict())
    out["lines"] = [
        dict(r)
        for r in db.execute(
            text(
                "SELECT bl.order_line_id, l.service_code, l.title, l.unit, l.rate_paise, bl.qty,"
                " bl.amount_paise FROM ra_bill_lines bl JOIN service_order_lines l"
                " ON l.id = bl.order_line_id WHERE bl.bill_id = :b ORDER BY l.line_no"
            ),
            {"b": bill_id},
        ).mappings()
    ]
    return out


def _totals(db: Session, order_id: uuid.UUID) -> dict[str, int]:
    row = db.execute(
        text(
            "SELECT coalesce(sum(taxable_paise), 0) AS billed,"
            " coalesce(sum(taxable_paise + gst_paise), 0) AS billed_gst,"
            " coalesce(sum(retention_paise), 0) AS retention,"
            " count(*) FILTER (WHERE status IN ('submitted', 'certified')) AS waiting,"
            " count(*) FILTER (WHERE status = 'submitted') AS to_certify,"
            " coalesce(sum(net_paise) FILTER (WHERE status = 'submitted'), 0) AS uncertified,"
            " coalesce(sum(net_paise) FILTER (WHERE status NOT IN ('submitted', 'paid')), 0)"
            " AS accrued,"
            " count(*) FILTER (WHERE status IN ('approved', 'invoiced', 'in_finance',"
            " 'cleared')) AS with_finance,"
            " coalesce(sum(net_paise) FILTER (WHERE status = 'paid'), 0) AS paid"
            " FROM ra_bills WHERE order_id = :o AND status <> 'rejected'"
        ),
        {"o": order_id},
    ).one()
    return {
        "billed_paise": int(row.billed),
        "billed_total_paise": int(row.billed_gst),  # with GST
        "retention_held_paise": int(row.retention),
        "bills_waiting": int(row.waiting),
        "bills_to_certify": int(row.to_certify),
        "to_certify_paise": int(row.uncertified),
        # Accepted for payment (certified or later) and not paid yet.
        "accrued_paise": int(row.accrued),
        "bills_in_finance": int(row.with_finance),
        "paid_paise": int(row.paid),
    }


def order_view(db: Session, order_id: uuid.UUID) -> dict[str, Any]:
    order = _order(db, order_id)
    out = dict(order._asdict())
    out["status"] = _sync(db, order)
    out["lines"] = _lines(db, order_id)
    out["totals"] = money(order.value_paise, order)
    out.update(_totals(db, order_id))
    out["billed_pct"] = (
        round(out["billed_paise"] * 100 / order.value_paise, 1) if order.value_paise else 0
    )
    out["equipment"] = equipment.of_order(db, order_id)
    out["bills"] = [
        bill_view(db, b)
        for b in db.scalars(
            text("SELECT id FROM ra_bills WHERE order_id = :o ORDER BY created_at"),
            {"o": order_id},
        )
    ]
    return out


def document(db: Session, actor: Principal, order_id: uuid.UUID) -> dict[str, Any]:
    """The order as it is printed and signed, with the vendor's registration and who
    approved it."""
    order = order_view(db, order_id)
    vendor = party_refs(db, actor.org_id, [order["vendor_org_id"]]).get(order["vendor_org_id"])
    request_id = order["approval_request_id"]
    keep = ("bills", "created_by", "approval_request_id", "retention_request_id")
    return {
        "order": {k: v for k, v in order.items() if k not in keep},
        "vendor": {"name": vendor.name, "gstin": vendor.gstin, "city": vendor.city}
        if vendor
        else None,
        "approved_by": workflow.signatures(db, request_id) if request_id else [],
    }


def answered(db: Session, requisition_ids: list[uuid.UUID]) -> dict[str, dict[str, Any]]:
    """The live direct order of each of these requisitions."""
    rows = db.execute(
        text(
            "SELECT requisition_id, id, order_no, status, end_date FROM service_orders"
            " WHERE requisition_id = ANY(CAST(:ids AS uuid[]))"
            " AND status NOT IN ('cancelled', 'rejected')"
        ),
        {"ids": [str(i) for i in requisition_ids]},
    )
    return {str(r.requisition_id): dict(r._mapping) for r in rows}


def list_orders(
    db: Session,
    *,
    status: str | None = None,
    vendor_org_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT id FROM service_orders WHERE"
            " (CAST(:v AS uuid) IS NULL OR vendor_org_id = :v)"
            " AND (CAST(:p AS uuid) IS NULL OR project_id = :p)"
            " ORDER BY created_at DESC LIMIT 500"
        ),
        {"v": vendor_org_id, "p": project_id},
    ).scalars()
    out = []
    deployed = equipment.counts(db)
    for oid in rows:
        order = _order(db, oid)
        st = _sync(db, order)
        if status is not None and st != status:
            continue
        out.append(
            {
                "id": order.id,
                "order_no": order.order_no,
                "title": order.title,
                "vendor_org_id": order.vendor_org_id,
                "project_id": order.project_id,
                "site": order.site,
                "work_type": order.work_type,
                "start_date": order.start_date,
                "end_date": order.end_date,
                "source_reference": order.source_reference,
                "status": st,
                "value_paise": order.value_paise,
                "total_paise": order.value_paise + _pct(order.value_paise, order.gst_bp),
                "equipment": deployed.get(oid, 0),
                **_totals(db, oid),
                "created_at": order.created_at,
            }
        )
    return out


COMMITTED = ("released", "acknowledged", "in_progress", "completed", "closed")


def committed(
    db: Session,
    actor: Principal,
    *,
    everything: bool = False,
    project_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """What the company has committed through service orders, per project and per month, in
    the shape of `purchase_orders.public.committed` so the two can be added.

    Committed means the order went to the vendor. The value is the work with its GST, as a
    purchase order's total is. Somebody who may not see the company's service orders gets
    their own projects only, unless the caller says they see `everything`.
    """
    scope = ""
    params: dict[str, Any] = {"s": list(COMMITTED)}
    if not (
        everything or "service_orders.view" in actor.permissions or sees_every_project(db, actor)
    ):
        scope = " AND project_id = ANY(:p)"
        params["p"] = list(projects_of(db, actor.user_id))
    if project_id is not None:
        scope += " AND project_id = :only"
        params["only"] = project_id
    rows = db.execute(
        text(
            "SELECT project_id, value_paise, gst_bp,"  # noqa: S608 - a fixed filter
            " to_char(date_trunc('month', released_at), 'YYYY-MM') AS month"
            f" FROM service_orders WHERE status = ANY(:s){scope}"
        ),
        params,
    ).all()
    projects: dict[str, dict[str, Any]] = {}
    months: dict[str, dict[str, Any]] = {}
    for r in rows:
        value = r.value_paise + _pct(r.value_paise, r.gst_bp)
        for key, name, into in (
            (str(r.project_id), "project_id", projects),
            (r.month, "month", months),
        ):
            row = into.setdefault(
                key, {name: key, "orders": 0, "committed_paise": 0, "committed_ex_gst_paise": 0}
            )
            row["orders"] += 1
            row["committed_paise"] += value
            row["committed_ex_gst_paise"] += r.value_paise
    return {
        "projects": list(projects.values()),
        "by_month": [months[m] for m in sorted(months)],
        "total_committed_paise": sum(p["committed_paise"] for p in projects.values()),
    }


def summary(db: Session, project_id: uuid.UUID | None = None) -> dict[str, int]:
    orders = list_orders(db, project_id=project_id)
    open_ = [o for o in orders if o["status"] in ("released", "acknowledged", "in_progress")]
    return {
        "open_orders": len(open_),
        "in_progress": sum(1 for o in orders if o["status"] == "in_progress"),
        "completed": sum(1 for o in orders if o["status"] in ("completed", "closed")),
        "awaiting_approval": sum(1 for o in orders if o["status"] == "pending_approval"),
        "value_ordered_paise": sum(
            o["value_paise"]
            for o in orders
            if o["status"] not in ("draft", "pending_approval", "rejected", "cancelled")
        ),
        "value_billed_paise": sum(o["billed_paise"] for o in orders),
        "retention_held_paise": sum(o["retention_held_paise"] for o in orders),
        "bills_to_certify_or_approve": sum(o["bills_waiting"] for o in orders),
        "bills_in_invoice_or_finance": sum(o["bills_in_finance"] for o in orders),
        "value_paid_paise": sum(o["paid_paise"] for o in orders),
    }


# -- for Receive Material (Service GRN) --------------------------------------------------------

RECEIPT_STATUSES = ("acknowledged", "in_progress")


def _receipt_view(db: Session, order: Any, status: str) -> dict[str, Any]:
    return {
        "id": order.id,
        "order_no": order.order_no,
        "title": order.title,
        "vendor_org_id": order.vendor_org_id,
        "project_id": order.project_id,
        "site": order.site,
        "status": status,
        "lines": [
            {
                "id": line["id"],
                "line_no": line["line_no"],
                "service_code": line["service_code"],
                "title": line["title"],
                "unit": line["unit"],
                "qty": line["qty"],
                "rate_paise": line["rate_paise"],
            }
            for line in _lines(db, order.id)
        ],
    }


def orders_for_receipt(db: Session) -> list[dict[str, Any]]:
    """Orders the vendor has acknowledged and that are not completed: the work that can be
    received at site (prototype: Service GRN tab, "acknowledged by contractor")."""
    out = []
    for oid in db.scalars(
        text(
            "SELECT id FROM service_orders WHERE status IN ('acknowledged', 'in_progress')"
            " ORDER BY created_at DESC LIMIT 500"
        )
    ):
        order = _order(db, oid)
        status = _sync(db, order)
        if status in RECEIPT_STATUSES:
            out.append(_receipt_view(db, order, status))
    return out
