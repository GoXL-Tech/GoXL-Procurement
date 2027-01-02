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
import json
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
from app.modules.rfq import awards, bulk, negotiation, quotes, scores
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
    " created_at, released_by, released_at, closed_at, close_reason, bulk_spec, package_id"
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
        # None for a bulk RFQ, which has the contract it asks for in `bulk` instead.
        "requisition_id": str(row.requisition_id) if row.requisition_id else None,
        "bulk": row.bulk_spec,
        # The first of the RFQs sent out together; None for one on its own.
        "package_id": str(row.package_id) if row.package_id else None,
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


def _together(db: Session, row: Any) -> list[Any]:
    """This RFQ and those sent out with it, in the order they were made."""
    if row.package_id is None:
        return [row]
    sql = f"SELECT {_COLUMNS} FROM rfqs WHERE package_id = :p ORDER BY number"  # noqa: S608
    return list(db.execute(text(sql), {"p": row.package_id}).all())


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
        "requisition_id": str(row.requisition_id) if row.requisition_id else None,
        "bulk": row.bulk_spec,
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
    out = _view(row, vendors_of(db, rfq_id), in_negotiation=negotiation.in_negotiation(db, rfq_id))
    keep = ("id", "number", "requisition_id", "description", "uom", "quantity", "status")
    answered = {str(v) for _, v in quotes.quoted(db, [rfq_id])}
    for vendor in out["vendors"]:
        vendor["quoted"] = vendor["vendor_org_id"] in answered
    out["package"] = [
        {k: v for k, v in _view(r).items() if k in keep}
        for r in (_together(db, row) if row.package_id else [])
    ]
    return out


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


def with_answers(db: Session, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each RFQ of a list with how many vendors were asked, how many have quoted, and where
    its award stands."""
    ids = [uuid.UUID(r["id"]) for r in rows]
    asked = {
        str(r.rfq_id): int(r.n)
        for r in db.execute(
            text(
                "SELECT rfq_id, count(*) AS n FROM rfq_vendors"
                " WHERE rfq_id = ANY(CAST(:ids AS uuid[])) GROUP BY rfq_id"
            ),
            {"ids": [str(i) for i in ids]},
        )
    }
    answered: dict[str, int] = {}
    for rfq_id, _ in quotes.quoted(db, ids):
        answered[str(rfq_id)] = answered.get(str(rfq_id), 0) + 1
    awarded = awards.statuses(db, ids)
    return [
        {
            **r,
            "vendors_asked": asked.get(r["id"], 0),
            "vendors_quoted": answered.get(r["id"], 0),
            "award_status": awarded.get(r["id"]),
        }
        for r in rows
    ]


def made_for(db: Session, requisition_ids: list[uuid.UUID]) -> list[dict[str, Any]]:
    """The latest RFQ of each of these requisitions, without who was asked or the terms."""
    rows = db.execute(
        text(
            "SELECT DISTINCT ON (requisition_id) requisition_id, id, number, status,"
            " quotation_deadline FROM rfqs WHERE requisition_id = ANY(CAST(:ids AS uuid[]))"
            " ORDER BY requisition_id, created_at DESC"
        ),
        {"ids": [str(i) for i in requisition_ids]},
    )
    return [dict(r) for r in rows.mappings()]


def queue(
    db: Session, actor: Principal, *, project_id: uuid.UUID | None = None
) -> list[dict[str, Any]]:
    """The "Requisition queue" tab: approved requisitions with no live RFQ yet, and not
    already bought through one that has been closed since."""
    approved = requisition_listing(db, actor, status="approved", project_id=project_id)
    taken = {
        str(r.requisition_id)
        for r in db.execute(
            text(
                "SELECT requisition_id FROM rfqs WHERE requisition_id IS NOT NULL"
                " AND status = ANY(CAST(:live AS text[]))"
            ),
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
    """Which of these requisitions have an award that still stands on any of their RFQs, or
    were called off from a bulk order."""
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
    return {of[i] for i in awards.awarded(db, list(of))} | awards.called_off(db, requisition_ids)


def counts(db: Session, actor: Principal, *, project_id: uuid.UUID | None = None) -> dict[str, int]:
    """The four count boxes at the top of the screen."""
    rfqs = listing(db, actor, project_id=project_id)
    return {
        "awaiting_rfq": len(queue(db, actor, project_id=project_id)),
        "open": sum(1 for r in rfqs if r["status"] == "open"),
        "pending_release": sum(1 for r in rfqs if r["status"] == "pending_release"),
        "closed": sum(1 for r in rfqs if r["status"] == "closed"),
    }


def suggest_vendors(
    db: Session, actor: Principal, requisition_id: uuid.UUID
) -> list[dict[str, Any]]:
    """Approved vendors that could quote, best first, each with why it is suggested."""
    requisition = get_requisition(db, actor, requisition_id)
    project = require_visible(db, actor, uuid.UUID(requisition["project_id"]))
    return ranked_vendors(db, actor, project.state, requisition.get("category"))


SAME_STATE, SERVES_STATE, MANUFACTURER = 12, 6, 4  # the prototype's points


def suggest_for_project(
    db: Session, actor: Principal, project_id: uuid.UUID
) -> list[dict[str, Any]]:
    """The same suggestions for a bulk RFQ, which has a project and no requisition."""
    return ranked_vendors(db, actor, require_visible(db, actor, project_id).state)


def ranked_vendors(
    db: Session, actor: Principal, state: str | None, category: str | None = None
) -> list[dict[str, Any]]:
    """The prototype's ranking: the vendor's performance score out of 100, plus points for
    the project's own state (or serving it) and for being the manufacturer.

    A vendor with no score yet is neither good nor bad: it is placed as an average scored
    vendor of this company would be, and its reason says "no performance record yet".
    Without Analytics & Reports there are no scores, and only the points decide.
    """
    known = scores.scores(db, actor)
    found: list[VendorRef] = eligible_vendors(db, actor.org_id, [category] if category else [])
    rated = [known[str(v.vendor_org_id)] for v in found if known and str(v.vendor_org_id) in known]
    average = sum(rated) / len(rated) if rated else 0
    out: list[tuple[float, dict[str, Any]]] = []
    for vendor in found:
        same_state = bool(state and vendor.state == state)
        serves = bool(state and state in vendor.operating_states)
        score = (known or {}).get(str(vendor.vendor_org_id))
        reasons = [f"offers {category}"] if category else []
        points = 0
        if same_state:
            points += SAME_STATE
            reasons.append(f"in {state}")
        elif serves:
            points += SERVES_STATE
            reasons.append(f"serves {state}")
        elif state:
            reasons.append("outside its usual area")
        if vendor.vendor_type:
            reasons.append(vendor.vendor_type)
        if vendor.vendor_type == "manufacturer":
            points += MANUFACTURER
        if score is not None:
            reasons.append(f"performance {score}/100")
        elif known is not None:
            reasons.append("no performance record yet")
        view = {
            "vendor_org_id": str(vendor.vendor_org_id),
            "name": vendor.name,
            "city": vendor.city,
            "state": vendor.state,
            "vendor_type": vendor.vendor_type,
            "categories": list(vendor.categories),
            "same_state": same_state,
            "performance_score": score,
            "why": ", ".join(reasons) or "an approved vendor of this company",
        }
        out.append((points + (average if score is None else score), view))
    out.sort(key=lambda x: (-x[0], x[1]["name"]))
    return [view for _, view in out]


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
    requisition = _ready(db, actor, requisition_id)
    _check_vendors(db, actor, vendor_org_ids)
    return _insert(
        db,
        actor,
        _asked(requisition, commercial_terms),
        vendor_org_ids,
        quotation_deadline=quotation_deadline,
        send_via=send_via,
    )


MAX_TOGETHER = 50


def create_package(
    db: Session,
    actor: Principal,
    *,
    requisition_ids: list[uuid.UUID],
    vendor_org_ids: list[uuid.UUID],
    quotation_deadline: dt.date | None = None,
    send_via: str = "portal",
    commercial_terms: str | None = None,
) -> list[dict[str, Any]]:
    """Several approved requisitions of one project sent to the same vendors together, one RFQ
    each. They need not have been asked for on the same form."""
    unique = list(dict.fromkeys(requisition_ids))
    if not 2 <= len(unique) <= MAX_TOGETHER:
        raise Conflict(f"choose 2 to {MAX_TOGETHER} requisitions to send together")
    ready = [_ready(db, actor, r) for r in unique]
    if len({r["project_id"] for r in ready}) > 1:
        raise Conflict("requisitions sent together belong to one project")
    _check_vendors(db, actor, vendor_org_ids)
    made = [
        _insert(
            db,
            actor,
            _asked(requisition, commercial_terms),
            vendor_org_ids,
            quotation_deadline=quotation_deadline,
            send_via=send_via,
        )
        for requisition in ready
    ]
    db.execute(
        text("UPDATE rfqs SET package_id = :first WHERE id = ANY(CAST(:ids AS uuid[]))"),
        {"first": made[0]["id"], "ids": [m["id"] for m in made]},
    )
    return [{**m, "package_id": made[0]["id"]} for m in made]


def _ready(db: Session, actor: Principal, requisition_id: uuid.UUID) -> dict[str, Any]:
    """A requisition that may go out for quotation now; else why it may not."""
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
        raise Conflict(f"requisition {requisition['number']} already has an RFQ out")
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
    return requisition


def _asked(requisition: dict[str, Any], commercial_terms: str | None) -> dict[str, Any]:
    """What is copied from the requisition onto its RFQ."""
    return {
        "requisition_id": uuid.UUID(requisition["id"]),
        "bulk_spec": None,
        "project_id": uuid.UUID(requisition["project_id"]),
        "description": requisition["description"],
        "uom": requisition["uom"],
        "quantity": requisition["quantity"],
        "category": requisition.get("category"),
        "required_by": requisition["required_by"],
        "commercial_terms": commercial_terms,
    }


def create_bulk(
    db: Session,
    actor: Principal,
    *,
    project_id: uuid.UUID,
    vendor_org_ids: list[uuid.UUID],
    quotation_deadline: dt.date | None = None,
    send_via: str = "portal",
    commercial_terms: str | None = None,
    **fields: Any,
) -> dict[str, Any]:
    """Ask vendors for a bulk rate; `project_id` is the project it is measured against."""
    spec = bulk.contract(
        db, actor, project_id=project_id, quotation_deadline=quotation_deadline, **fields
    )
    _check_vendors(db, actor, vendor_org_ids)
    return _insert(
        db,
        actor,
        {
            "requisition_id": None,
            "bulk_spec": json.dumps(spec),
            "project_id": project_id,
            "description": spec["description"],
            "uom": spec["uom"],
            "quantity": spec["quantity"],
            "category": None,
            "required_by": spec["valid_till"],  # the last day a site may still need it
            "commercial_terms": bulk.for_vendors(spec, commercial_terms),
        },
        vendor_org_ids,
        quotation_deadline=quotation_deadline,
        send_via=send_via,
    )


def _insert(
    db: Session,
    actor: Principal,
    asked: dict[str, Any],
    vendor_org_ids: list[uuid.UUID],
    *,
    quotation_deadline: dt.date | None,
    send_via: str,
) -> dict[str, Any]:
    rfq_id = uuid.uuid4()
    number = db.scalar(
        text("SELECT rfq_next_number(:o, :y)"),
        {"o": actor.org_id, "y": dt.date.today().year},
    )
    db.execute(
        text(
            "INSERT INTO rfqs (id, org_id, number, requisition_id, bulk_spec, project_id,"
            " description, uom, quantity, category, required_by, quotation_deadline, send_via,"
            " commercial_terms, created_by)"
            " VALUES (:id, :o, :no, :requisition_id, CAST(:bulk_spec AS jsonb), :project_id,"
            " :description, :uom, :quantity, :category, :required_by, :deadline, :via,"
            " :commercial_terms, :by)"
        ),
        {
            **asked,
            "id": rfq_id,
            "o": actor.org_id,
            "no": number,
            "deadline": quotation_deadline,
            "via": send_via,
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
    requisition_id = asked["requisition_id"]
    record(
        db,
        org_id=actor.org_id,
        action="rfq.created",
        actor_user_id=actor.user_id,
        subject_type="rfq",
        subject_id=str(rfq_id),
        data={
            "ref": _row(db, rfq_id).number,
            "requisition_id": str(requisition_id) if requisition_id else None,
            "vendors": len(vendor_org_ids),
        },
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
    for each in _together(db, row):  # what goes out together goes to the same vendors
        db.execute(text("DELETE FROM rfq_vendors WHERE rfq_id = :r"), {"r": each.id})
        for vendor_org_id in dict.fromkeys(vendor_org_ids):
            db.execute(
                text("INSERT INTO rfq_vendors (rfq_id, org_id, vendor_org_id) VALUES (:r, :o, :v)"),
                {"r": each.id, "o": actor.org_id, "v": vendor_org_id},
            )
    return _view(_row(db, rfq_id), vendors_of(db, rfq_id))


def submit_for_release(db: Session, actor: Principal, rfq_id: uuid.UUID) -> dict[str, Any]:
    """An Officer's RFQ waits for a Manager (the founder's release rule)."""
    row = _row(db, rfq_id)
    _require_may_see(db, actor, row.project_id)
    if row.status != "draft":
        raise Conflict(f"an RFQ that is {row.status} is not waiting to be sent")
    db.execute(
        text(
            "UPDATE rfqs SET status = 'pending_release', updated_at = now()"
            " WHERE (id = :r OR package_id = :p) AND status = 'draft'"
        ),
        {"r": rfq_id, "p": row.package_id},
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
    rows = [r for r in _together(db, row) if r.status in ("draft", "pending_release")]
    for at, each in enumerate(rows):
        _send(db, actor, each, invited, deadline, together=len(rows), first=at == 0)
    return _view(_row(db, rfq_id), vendors_of(db, rfq_id))


def _send(
    db: Session,
    actor: Principal,
    row: Any,
    invited: list[uuid.UUID],
    deadline: dt.date,
    *,
    together: int,
    first: bool,
) -> None:
    rfq_id = row.id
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
        data={
            "ref": row.number,
            "note": f"{len(invited)} vendors invited",
            "vendors": len(invited),
            "deadline": deadline.isoformat(),
        },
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
            "requisition_id": str(row.requisition_id) if row.requisition_id else None,
            "vendor_org_ids": [str(v) for v in invited],
            "quotation_deadline": deadline.isoformat(),
            # Sent out with others: one message is enough, about the first of them.
            "together": together,
            "announce": first,
        },
    )


def remind(db: Session, actor: Principal, rfq_id: uuid.UUID) -> dict[str, Any]:
    """ "Send reminder" on the screen. Recorded here; the Notification Center delivers."""
    row = _row(db, rfq_id)
    _require_may_see(db, actor, row.project_id)
    if row.status != "open":
        raise Conflict("only an open RFQ can be chased")
    db.execute(
        text(
            "UPDATE rfq_vendors SET reminded_at = now() WHERE rfq_id IN (SELECT id FROM rfqs"
            " WHERE (id = :r OR package_id = :p) AND status = 'open')"
        ),
        {"r": rfq_id, "p": row.package_id},
    )
    record(
        db,
        org_id=actor.org_id,
        action="rfq.reminded",
        actor_user_id=actor.user_id,
        subject_type="rfq",
        subject_id=str(rfq_id),
        data={"ref": row.number, "note": "Reminder sent to the invited vendors"},
    )
    answered = {str(v) for _, v in quotes.quoted(db, [rfq_id])}
    publish(
        db,
        org_id=actor.org_id,
        module=MODULE,
        event_type="rfq.reminded",
        version=1,
        payload={
            "rfq_id": str(rfq_id),
            # Who has quoted already has nothing to be reminded of.
            "vendor_org_ids": [
                v["vendor_org_id"]
                for v in vendors_of(db, rfq_id)
                if v["vendor_org_id"] not in answered
            ],
        },
    )
    return _view(_row(db, rfq_id), vendors_of(db, rfq_id))


def close(
    db: Session,
    actor: Principal,
    rfq_id: uuid.UUID,
    *,
    reason: str | None = None,
    whole_package: bool = False,
) -> dict[str, Any]:
    """Stop asking. One RFQ, or with `whole_package` everything still live that went with it."""
    row = _row(db, rfq_id)
    _require_may_see(db, actor, row.project_id)
    if row.status in ("closed", "cancelled"):
        raise Conflict(f"this RFQ is already {row.status}")
    rows = [r for r in _together(db, row) if r.status in LIVE] if whole_package else [row]
    for at, each in enumerate(rows):
        _close(db, actor, each, reason, announce=at == 0)
    return _view(_row(db, rfq_id), vendors_of(db, rfq_id))


def _close(db: Session, actor: Principal, row: Any, reason: str | None, *, announce: bool) -> None:
    rfq_id = row.id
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
        data={"ref": row.number, "reason": reason},
    )
    publish(
        db,
        org_id=actor.org_id,
        module=MODULE,
        event_type="rfq.closed",
        version=1,
        payload={
            "rfq_id": str(rfq_id),
            "status": status,
            "reason": reason,
            "announce": announce,
        },
    )
