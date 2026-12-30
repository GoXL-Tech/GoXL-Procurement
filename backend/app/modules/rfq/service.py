"""RFQ Management (screen 13): asking approved vendors for a rate.

One RFQ comes from one approved requisition. What the requisition asked for is copied onto
the RFQ when it is made, because a vendor quotes against what it was sent and a later edit
upstream must not silently change the question.

Two founder rules shape everything here:

- **At least two vendors.** An RFQ cannot go out to one.
- **The release rule.** A Procurement Manager releases at once; an Officer's RFQ waits as
  `pending_release` for a Manager. Nothing reaches a vendor until it is `open`.

Eligibility is not this module's to judge. `vendors.public.is_eligible` decides, and it is
asked again at release, not only when a vendor is added: a vendor suspended in between
must not receive the RFQ (ADR-0004, contract X1).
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
from app.core.principal import Principal
from app.modules.requisitions.public import approved_left_for
from app.modules.requisitions.public import get as get_requisition
from app.modules.requisitions.public import listing as requisition_listing
from app.modules.rfq import awards, negotiation
from app.modules.vendors.public import VendorRef, eligible_vendors, is_eligible
from app.platform.audit.public import record
from app.platform.projects.public import projects_of, require_visible, sees_every_project

MODULE = "rfq"
CAPABILITY = "rfq.core"
MIN_VENDORS = 2
MAX_VENDORS = 50
LIVE = ("draft", "pending_release", "open")
RELEASE = "rfq.release"
VIEW_ALL = "rfq.view_all"

_COLUMNS = (
    "id, number, requisition_id, project_id, description, uom, quantity, category,"
    " required_by, status, quotation_deadline, send_via, commercial_terms, created_by,"
    " created_at, released_by, released_at, closed_at, close_reason"
)


def _view(
    row: Any,
    vendors: list[dict[str, Any]] | None = None,
    *,
    in_negotiation: bool | None = None,
) -> dict[str, Any]:
    out = {
        "id": str(row.id),
        "number": row.number,
        "requisition_id": str(row.requisition_id),
        "project_id": str(row.project_id),
        "description": row.description,
        "uom": row.uom,
        "quantity": str(row.quantity),
        "category": row.category,
        "required_by": row.required_by.isoformat(),
        "status": row.status,
        "quotation_deadline": (
            row.quotation_deadline.isoformat() if row.quotation_deadline else None
        ),
        "send_via": row.send_via,
        "commercial_terms": row.commercial_terms,
        # The "Negotiation" stage, from Negotiation & Reverse Auction. `None` means there
        # is nobody to ask - no licence, or the module is not installed - which is not the
        # same as "not in a negotiation", so the screen shows no stage rather than a false
        # one.
        "in_negotiation": in_negotiation,
        "created_by": str(row.created_by),
        "created_at": row.created_at.isoformat(),
        "released_by": str(row.released_by) if row.released_by else None,
        "released_at": row.released_at.isoformat() if row.released_at else None,
        "closed_at": row.closed_at.isoformat() if row.closed_at else None,
        "close_reason": row.close_reason,
    }
    if vendors is not None:
        out["vendors"] = vendors
    return out


def _row(db: Session, rfq_id: uuid.UUID) -> Any:
    row = db.execute(
        text(f"SELECT {_COLUMNS} FROM rfqs WHERE id = :r"),  # noqa: S608 - fixed column list
        {"r": rfq_id},
    ).one_or_none()
    if row is None:
        raise NotAvailable()
    return row


# -- reading ----------------------------------------------------------------------------------


def for_order(db: Session, rfq_id: uuid.UUID) -> dict[str, Any]:
    """What a purchase order needs from the RFQ it was awarded against.

    No `actor`, unlike `get`: the caller is the relay handler that raises the PO when the
    approval engine decides, and there is no person in that transaction. Row-level
    security still confines the read to the company whose tenant session it runs in, and
    nothing here is narrowed by project, because a company-level fact is being copied onto
    a contract rather than shown to somebody.
    """
    row = _row(db, rfq_id)
    return {
        "id": str(row.id),
        "number": row.number,
        "requisition_id": str(row.requisition_id),
        "project_id": str(row.project_id),
        "description": row.description,
        "uom": row.uom,
        "quantity": row.quantity,
        "category": row.category,
        "required_by": row.required_by,
    }


def sees_all(db: Session, actor: Principal) -> bool:
    return VIEW_ALL in actor.permissions or sees_every_project(db, actor)


def _require_may_see(db: Session, actor: Principal, project_id: uuid.UUID) -> None:
    if sees_all(db, actor):
        return
    if project_id not in set(projects_of(db, actor.user_id)):
        raise NotAvailable()


def vendors_of(db: Session, rfq_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT vendor_org_id, invited_at, reminded_at FROM rfq_vendors"
            " WHERE rfq_id = :r ORDER BY added_at"
        ),
        {"r": rfq_id},
    ).all()
    return [
        {
            "vendor_org_id": str(r.vendor_org_id),
            "invited_at": r.invited_at.isoformat() if r.invited_at else None,
            "reminded_at": r.reminded_at.isoformat() if r.reminded_at else None,
        }
        for r in rows
    ]


def get(db: Session, actor: Principal, rfq_id: uuid.UUID) -> dict[str, Any]:
    row = _row(db, rfq_id)
    _require_may_see(db, actor, row.project_id)
    return _view(row, vendors_of(db, rfq_id), in_negotiation=negotiation.in_negotiation(db, rfq_id))


def listing(
    db: Session,
    actor: Principal,
    *,
    project_id: uuid.UUID | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    where = ["TRUE"]
    params: dict[str, Any] = {}
    if not sees_all(db, actor):
        mine = [str(p) for p in projects_of(db, actor.user_id)]
        if not mine:
            return []
        where.append("project_id = ANY(CAST(:ids AS uuid[]))")
        params["ids"] = mine
    if project_id is not None:
        where.append("project_id = :p")
        params["p"] = project_id
    if status is not None:
        where.append("status = :s")
        params["s"] = status
    sql = (
        "SELECT "  # noqa: S608 - a fixed column list and fixed conditions
        f"{_COLUMNS}"
        f" FROM rfqs WHERE {' AND '.join(where)} ORDER BY created_at DESC"
    )
    # One ask per row: Negotiation publishes one RFQ at a time. See `negotiation.py`.
    return [
        _view(r, in_negotiation=negotiation.in_negotiation(db, uuid.UUID(str(r.id))))
        for r in db.execute(text(sql), params).all()
    ]


def queue(db: Session, actor: Principal) -> list[dict[str, Any]]:
    """The "Requisition queue" tab: approved requisitions with no live RFQ yet, and not
    already bought through one that has been closed since."""
    approved = requisition_listing(db, actor, status="approved")
    taken = {
        str(r.requisition_id)
        for r in db.execute(
            text("SELECT requisition_id FROM rfqs WHERE status = ANY(CAST(:live AS text[]))"),
            {"live": list(LIVE)},
        ).all()
    }
    waiting = [r for r in approved if r["id"] not in taken]
    bought = _bought(db, [uuid.UUID(r["id"]) for r in waiting])
    return [r for r in waiting if uuid.UUID(r["id"]) not in bought]


def rfqs_of_requisition(db: Session, requisition_id: uuid.UUID) -> list[uuid.UUID]:
    """Every RFQ ever made for one requisition, whatever its status."""
    rows = db.scalars(
        text("SELECT id FROM rfqs WHERE requisition_id = :r ORDER BY created_at"),
        {"r": requisition_id},
    )
    return [uuid.UUID(str(i)) for i in rows]


def _bought(db: Session, requisition_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Which of these requisitions have an award that still stands on any of their RFQs."""
    if not requisition_ids:
        return set()
    of = {
        uuid.UUID(str(r.id)): uuid.UUID(str(r.requisition_id))
        for r in db.execute(
            text(
                "SELECT id, requisition_id FROM rfqs"
                " WHERE requisition_id = ANY(CAST(:ids AS uuid[]))"
            ),
            {"ids": [str(i) for i in requisition_ids]},
        ).all()
    }
    return {of[i] for i in awards.awarded(db, list(of))}


def counts(db: Session, actor: Principal) -> dict[str, int]:
    """The four count boxes at the top of the screen."""
    rfqs = listing(db, actor)
    return {
        "awaiting_rfq": len(queue(db, actor)),
        "open": sum(1 for r in rfqs if r["status"] == "open"),
        "pending_release": sum(1 for r in rfqs if r["status"] == "pending_release"),
        "closed": sum(1 for r in rfqs if r["status"] == "closed"),
    }


def suggest_vendors(
    db: Session, actor: Principal, requisition_id: uuid.UUID
) -> list[dict[str, Any]]:
    """Approved vendors that could quote, best first.

    The reference calls this an AI suggestion and shows a "why matched" line. What can be
    known from the data today is the category match and whether the vendor is in the
    project's own state, so that is what is offered and that is what the reason says. The
    rest of the reference's ranking - past performance score, on-time percentage - is not
    stored by anybody yet, and `ai_gateway` is not built.
    """
    requisition = get_requisition(db, actor, requisition_id)
    project = require_visible(db, actor, uuid.UUID(requisition["project_id"]))
    category = requisition.get("category")
    found: list[VendorRef] = eligible_vendors(db, actor.org_id, [category] if category else [])
    out = []
    for vendor in found:
        same_state = bool(project.state and vendor.state == project.state)
        reasons = []
        if category:
            reasons.append(f"offers {category}")
        if same_state:
            reasons.append(f"in {project.state}")
        out.append(
            {
                "vendor_org_id": str(vendor.vendor_org_id),
                "name": vendor.name,
                "city": vendor.city,
                "state": vendor.state,
                "categories": list(vendor.categories),
                "same_state": same_state,
                "why": ", ".join(reasons) or "an approved vendor of this company",
            }
        )
    out.sort(key=lambda v: (not v["same_state"], v["name"]))
    return out


# -- writing ----------------------------------------------------------------------------------


def create(
    db: Session,
    actor: Principal,
    *,
    requisition_id: uuid.UUID,
    vendor_org_ids: list[uuid.UUID],
    quotation_deadline: dt.date | None = None,
    send_via: str = "portal",
    commercial_terms: str | None = None,
) -> dict[str, Any]:
    """Make an RFQ from an approved requisition and invite vendors to it."""
    requisition = get_requisition(db, actor, requisition_id)
    if requisition["status"] != "approved":
        raise Conflict(
            f"a requisition goes out for quotation once it is approved; this one is"
            f" {requisition['status']}"
        )
    project_id = uuid.UUID(requisition["project_id"])
    require_visible(db, actor, project_id)
    if db.scalar(
        text(
            "SELECT 1 FROM rfqs WHERE requisition_id = :r AND status = ANY(CAST(:live AS text[]))"
        ),
        {"r": requisition_id, "live": list(LIVE)},
    ):
        raise Conflict("this requisition already has an RFQ out")
    if _bought(db, [requisition_id]):
        raise Conflict(
            "this requisition is already bought: a vendor was awarded on its earlier RFQ."
            " Cancel that order first if it must be bought again"
        )
    left = approved_left_for(db, requisition_id)
    if left is not None and Decimal(str(requisition["quantity"])) > left:
        raise Conflict(
            f"only {left} {requisition['uom']} of the approved project quantity is still"
            " free: the rest has been ordered since this requisition was approved"
        )
    _check_vendors(db, actor, vendor_org_ids)

    rfq_id = uuid.uuid4()
    number = db.scalar(
        text("SELECT rfq_next_number(:o, :y)"),
        {"o": actor.org_id, "y": dt.date.today().year},
    )
    db.execute(
        text(
            "INSERT INTO rfqs (id, org_id, number, requisition_id, project_id, description,"
            " uom, quantity, category, required_by, quotation_deadline, send_via,"
            " commercial_terms, created_by)"
            " VALUES (:id, :o, :no, :req, :p, :desc, :uom, :qty, :cat, :req_by, :deadline,"
            " :via, :terms, :by)"
        ),
        {
            "id": rfq_id,
            "o": actor.org_id,
            "no": number,
            "req": requisition_id,
            "p": project_id,
            "desc": requisition["description"],
            "uom": requisition["uom"],
            "qty": requisition["quantity"],
            "cat": requisition.get("category"),
            "req_by": requisition["required_by"],
            "deadline": quotation_deadline,
            "via": send_via,
            "terms": commercial_terms,
            "by": actor.user_id,
        },
    )
    for vendor_org_id in vendor_org_ids:
        db.execute(
            text(
                "INSERT INTO rfq_vendors (rfq_id, org_id, vendor_org_id)"
                " VALUES (:r, :o, :v) ON CONFLICT DO NOTHING"
            ),
            {"r": rfq_id, "o": actor.org_id, "v": vendor_org_id},
        )
    record(
        db,
        org_id=actor.org_id,
        action="rfq.created",
        actor_user_id=actor.user_id,
        subject_type="rfq",
        subject_id=str(rfq_id),
        data={"requisition_id": str(requisition_id), "vendors": len(vendor_org_ids)},
    )
    return _view(_row(db, rfq_id), vendors_of(db, rfq_id))


def _check_vendors(db: Session, actor: Principal, vendor_org_ids: list[uuid.UUID]) -> None:
    unique = list(dict.fromkeys(vendor_org_ids))
    if len(unique) < MIN_VENDORS:
        raise Conflict(f"an RFQ goes to at least {MIN_VENDORS} vendors")
    if len(unique) > MAX_VENDORS:
        raise Conflict(f"an RFQ goes to at most {MAX_VENDORS} vendors")
    refused = [v for v in unique if not is_eligible(db, actor.org_id, v)]
    if refused:
        raise Conflict(
            "these vendors are not approved for this company, or are suspended:"
            f" {', '.join(str(v) for v in refused)}"
        )


def set_vendors(
    db: Session, actor: Principal, rfq_id: uuid.UUID, vendor_org_ids: list[uuid.UUID]
) -> dict[str, Any]:
    row = _row(db, rfq_id)
    _require_may_see(db, actor, row.project_id)
    if row.status not in ("draft", "pending_release"):
        raise Conflict(f"an RFQ that is {row.status} cannot change its vendors")
    _check_vendors(db, actor, vendor_org_ids)
    db.execute(text("DELETE FROM rfq_vendors WHERE rfq_id = :r"), {"r": rfq_id})
    for vendor_org_id in dict.fromkeys(vendor_org_ids):
        db.execute(
            text("INSERT INTO rfq_vendors (rfq_id, org_id, vendor_org_id) VALUES (:r, :o, :v)"),
            {"r": rfq_id, "o": actor.org_id, "v": vendor_org_id},
        )
    return _view(_row(db, rfq_id), vendors_of(db, rfq_id))


def submit_for_release(db: Session, actor: Principal, rfq_id: uuid.UUID) -> dict[str, Any]:
    """An Officer's RFQ waits for a Manager (the founder's release rule)."""
    row = _row(db, rfq_id)
    _require_may_see(db, actor, row.project_id)
    if row.status != "draft":
        raise Conflict(f"an RFQ that is {row.status} is not waiting to be sent")
    db.execute(
        text("UPDATE rfqs SET status = 'pending_release', updated_at = now() WHERE id = :r"),
        {"r": rfq_id},
    )
    return _view(_row(db, rfq_id), vendors_of(db, rfq_id))


def release(
    db: Session, actor: Principal, rfq_id: uuid.UUID, *, quotation_deadline: dt.date | None = None
) -> dict[str, Any]:
    """Send it to the vendors. Only a Manager may, whoever prepared it."""
    if RELEASE not in actor.permissions:
        raise Forbidden("only a Procurement Manager releases an RFQ to vendors")
    row = _row(db, rfq_id)
    _require_may_see(db, actor, row.project_id)
    if row.status not in ("draft", "pending_release"):
        raise Conflict(f"an RFQ that is {row.status} cannot be released")
    deadline = quotation_deadline or row.quotation_deadline
    if deadline is None:
        raise Conflict("an RFQ goes out with a quotation deadline")
    if deadline < dt.date.today():
        raise Conflict("the quotation deadline has already passed")
    invited = [uuid.UUID(v["vendor_org_id"]) for v in vendors_of(db, rfq_id)]
    # Asked again here, not only when the vendor was added: a vendor suspended in between
    # must not receive the RFQ (ADR-0004).
    _check_vendors(db, actor, invited)
    db.execute(
        text(
            "UPDATE rfqs SET status = 'open', quotation_deadline = :d, released_by = :by,"
            " released_at = now(), updated_at = now() WHERE id = :r"
        ),
        {"d": deadline, "by": actor.user_id, "r": rfq_id},
    )
    db.execute(text("UPDATE rfq_vendors SET invited_at = now() WHERE rfq_id = :r"), {"r": rfq_id})
    record(
        db,
        org_id=actor.org_id,
        action="rfq.released",
        actor_user_id=actor.user_id,
        subject_type="rfq",
        subject_id=str(rfq_id),
        data={"vendors": len(invited), "deadline": deadline.isoformat()},
    )
    publish(
        db,
        org_id=actor.org_id,
        module=MODULE,
        event_type="rfq.released",
        version=1,
        payload={
            "rfq_id": str(rfq_id),
            "number": row.number,
            "requisition_id": str(row.requisition_id),
            "vendor_org_ids": [str(v) for v in invited],
            "quotation_deadline": deadline.isoformat(),
        },
    )
    return _view(_row(db, rfq_id), vendors_of(db, rfq_id))


def remind(db: Session, actor: Principal, rfq_id: uuid.UUID) -> dict[str, Any]:
    """ "Send reminder" on the screen. Recorded here; the Notification Center delivers."""
    row = _row(db, rfq_id)
    _require_may_see(db, actor, row.project_id)
    if row.status != "open":
        raise Conflict("only an open RFQ can be chased")
    db.execute(text("UPDATE rfq_vendors SET reminded_at = now() WHERE rfq_id = :r"), {"r": rfq_id})
    record(
        db,
        org_id=actor.org_id,
        action="rfq.reminded",
        actor_user_id=actor.user_id,
        subject_type="rfq",
        subject_id=str(rfq_id),
    )
    return _view(_row(db, rfq_id), vendors_of(db, rfq_id))


def close(
    db: Session, actor: Principal, rfq_id: uuid.UUID, *, reason: str | None = None
) -> dict[str, Any]:
    row = _row(db, rfq_id)
    _require_may_see(db, actor, row.project_id)
    if row.status in ("closed", "cancelled"):
        raise Conflict(f"this RFQ is already {row.status}")
    status = "closed" if row.status == "open" else "cancelled"
    db.execute(
        text(
            "UPDATE rfqs SET status = :s, closed_at = now(), close_reason = :why,"
            " updated_at = now() WHERE id = :r"
        ),
        {"s": status, "why": reason, "r": rfq_id},
    )
    record(
        db,
        org_id=actor.org_id,
        action=f"rfq.{status}",
        actor_user_id=actor.user_id,
        subject_type="rfq",
        subject_id=str(rfq_id),
        data={"reason": reason},
    )
    publish(
        db,
        org_id=actor.org_id,
        module=MODULE,
        event_type="rfq.closed",
        version=1,
        payload={"rfq_id": str(rfq_id), "status": status, "reason": reason},
    )
    return _view(_row(db, rfq_id), vendors_of(db, rfq_id))
