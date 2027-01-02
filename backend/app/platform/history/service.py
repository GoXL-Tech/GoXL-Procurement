"""History log (Analytics & Reports): who did what, when, across the company.

Reads the append-only audit log through `audit.public` (this module owns no tables) and
adds plain-English labels and people's names. Only the company's own events are visible
(RLS); people outside the company (e.g. the GoXL platform activating the workspace, or a
vendor) are shown without their names.
"""

from __future__ import annotations

import csv
import io
import re
import uuid
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.platform.access.public import people_roles, role_names
from app.platform.audit.public import Words, actions_and_actors, count, record, search
from app.platform.identity.public import tenant_users

IST = ZoneInfo("Asia/Kolkata")
PAGE = 50
MAX_PAGE = 200
MAX_EXPORT = 10_000

# The first part of an action name ("vendors.relationship_approved") is its area.
AREAS: dict[str, str] = {
    "access": "Users & access",
    "identity": "Sign-in & accounts",
    "organisation": "Company settings",
    "documents": "Files",
    "entitlements": "Licences",
    "job": "Background jobs",
    "vendors": "Vendors",
    "workflow": "Approvals",
    "history": "History log",
}


def area_of(action: str) -> str:
    return action.split(".", 1)[0]


def area_name(area: str) -> str:
    return AREAS.get(area, area.replace("_", " ").capitalize())


# What the buying chain's actions are called; the others are their own words.
LABELS: dict[str, str] = {
    "requisitions.created": "Requisition created",
    "requisitions.submitted": "Requisition submitted",
    "requisitions.withdrawn": "Requisition withdrawn",
    "rfq.created": "RFQ created",
    "rfq.released": "RFQ released",
    "rfq.reminded": "Reminder sent",
    "rfq.closed": "RFQ closed",
    "rfq.cancelled": "RFQ cancelled",
    "quotations.awarded": "Vendor chosen",
    "negotiation.proposed": "Shortlist proposed",
    "negotiation.technical_approved": "Shortlist approved (technical)",
    "negotiation.commercial_approved": "Shortlist approved (commercial)",
    "negotiation.round_started": "Negotiation round started",
    "negotiation.round_closed": "Negotiation round closed",
    "negotiation.finalised": "Negotiation closed",
    "negotiation.cancelled": "Negotiation cancelled",
    "workflow.request_started": "Approval requested",
    "workflow.step_approved": "Approved",
    "workflow.step_rejected": "Rejected",
    "workflow.step_clarify": "Clarification asked",
    "purchase_orders.issued": "PO generated",
    "purchase_orders.cancelled": "PO cancelled",
    "purchase_orders.closed": "PO closed",
    "receiving.challan_recorded": "Challan recorded",
    "receiving.grn_recorded": "GRN recorded",
    "receiving.grn_confirmed": "GRN confirmed",
    "bulk_orders.order_placed": "Bulk order placed",
    "bulk_orders.call_off_released": "Call-off released",
    "service_orders.order_created": "Service order created",
    "service_orders.order_submitted": "Service order submitted",
    "service_orders.order_released": "Service order released",
    "service_orders.order_acknowledged": "Service order acknowledged",
    "service_orders.order_completed": "Service order completed",
    "service_orders.ra_bill_submitted": "Running bill submitted",
    "service_orders.ra_bill_certified": "Running bill certified",
    "service_orders.ra_bill_approved": "Running bill approved",
    "service_orders.ra_bill_paid": "Running bill paid",
    "identity.login": "Signed in",
}
# The parts of an event that name its record, the clearest first.
REFERENCES = (
    "ref", "number", "invoice_no", "reference", "item_code", "service_code", "asset_no",
    "challan_no", "utr", "code", "name", "filename",
)  # fmt: skip
LONGEST = 160
UNSAID = ("purpose", "module", "owner_module", "ladder", "automatic", "step_no", "steps", "role")


def action_label(action: str, data: dict[str, Any] | None = None) -> str:
    """'vendors.relationship_approved' -> 'Relationship approved'."""
    if action in LABELS:
        if action == "negotiation.round_started" and (data or {}).get("round"):
            return f"Negotiation round {(data or {})['round']} started"
        steps = (data or {}).get("steps")
        return LABELS[action] + (f" (step {data['step_no']}/{steps})" if data and steps else "")
    rest = action.split(".", 1)[1] if "." in action else action
    words = rest.replace("_", " ").strip()
    return words[:1].upper() + words[1:]


def reference(data: dict[str, Any]) -> str | None:
    return next((str(data[k]) for k in REFERENCES if data.get(k)), None)


def _rupees(paise: int) -> str:
    """Whole rupees the Indian way: 109233333 -> '\u20b910,92,333'."""
    digits = str(round(abs(paise) / 100))
    head, tail = digits[:-3], digits[-3:]
    pairs = [head[max(0, i - 2) : i] for i in range(len(head), 0, -2)][::-1]
    return ("-" if paise < 0 else "") + "\u20b9" + ",".join([*pairs, tail])


def detail(data: dict[str, Any]) -> str | None:
    """One line on what happened: the event's own note, else the plain values it carries."""
    if data.get("note"):
        return str(data["note"])[:LONGEST]
    said = reference(data)
    parts = []
    for key, value in data.items():
        if value in (None, "", False) or isinstance(value, dict | list) or str(value) == said:
            continue
        if key == "ref" or key.endswith("_id") or key in UNSAID:
            continue
        name = key.removesuffix("_paise").removesuffix("_bp").replace("_", " ")
        if key.endswith("_paise"):
            value = _rupees(int(value))
        elif key.endswith("_bp"):
            value = f"{int(value) / 100:g}%"
        elif re.fullmatch(r"-?\d+\.\d+", str(value)):
            value = str(value).rstrip("0").rstrip(".")
        parts.append(name if value is True else f"{name}: {str(value).replace('_', ' ')}")
    return ", ".join(parts)[:LONGEST] or None


def _day_start(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=IST)


def _names(db: Session) -> dict[uuid.UUID, str]:
    return {
        uuid.UUID(str(u["user_id"])): str(u["full_name"] or u["email"] or u["phone"] or "User")
        for u in tenant_users(db)
    }


def _roles(db: Session) -> dict[uuid.UUID, str]:
    """Everyone in the company -> what their roles are called."""
    called = role_names(db)
    return {
        user: ", ".join(called.get(code, code) for code in codes)
        for user, codes in people_roles(db).items()
    }


def _person(row: dict[str, Any]) -> uuid.UUID | None:
    """Who did it. A sign-in names nobody as its doer: it is about the person."""
    if row["actor_user_id"] is None and row["action"] == "identity.login":
        return uuid.UUID(str(row["subject_id"]))
    actor: uuid.UUID | None = row["actor_user_id"]
    return actor


def _shape(
    row: dict[str, Any], names: dict[uuid.UUID, str], roles: dict[uuid.UUID, str]
) -> dict[str, Any]:
    actor = _person(row)
    name = names.get(actor) if actor else None
    area = area_of(row["action"])
    return {
        "id": row["id"],
        "occurred_at": row["occurred_at"],
        "area": area,
        "area_name": area_name(area),
        "action": row["action"],
        "action_label": action_label(row["action"], row["data"]),
        "who": {
            "user_id": actor if name else None,
            "name": name or ("System" if actor is None else None),
            "role": roles.get(actor) if actor and name else None,
            "outside_company": actor is not None and name is None,
        },
        "subject_type": row["subject_type"],
        "subject_id": row["subject_id"],
        "reference": reference(row["data"]),
        "detail": detail(row["data"])
        or ((roles.get(actor) if actor else None) if row["action"] == "identity.login" else None),
        "details": row["data"],
    }


def _narrowed(
    db: Session,
    *,
    user_id: uuid.UUID | None = None,
    role: str | None = None,
    area: str | None = None,
    action: str | None = None,
    subject_type: str | None = None,
    subject_id: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    q: str | None = None,
) -> dict[str, Any]:
    """The screen's filters in the audit log's own terms. Dates are calendar days in India
    time, both inclusive. `q` looks in what happened, who did it, and the record."""
    out: dict[str, Any] = {
        "actor_user_id": user_id,
        "action_prefix": area,
        "action": action,
        "subject_type": subject_type,
        "subject_id": subject_id,
        "since": _day_start(date_from) if date_from else None,
        "until": _day_start(date_to + timedelta(days=1)) if date_to else None,
    }
    if role:
        out["actor_user_ids"] = [u for u, codes in people_roles(db).items() if role in codes]
    sought = (q or "").strip().lower()
    if sought:
        actions, _ = actions_and_actors(db)
        out["words"] = Words(
            sought,
            actions=[a for a in actions if sought in action_label(a).lower()],
            people=[u for u, name in _names(db).items() if sought in name.lower()],
        )
    return out


def events(
    db: Session, *, before_id: int | None = None, limit: int = PAGE, **filters_: Any
) -> dict[str, Any]:
    """One page, newest first, and how many events the filters find in all."""
    limit = max(1, min(limit, MAX_PAGE))
    narrowed = _narrowed(db, **filters_)
    rows = search(db, before_id=before_id, limit=limit + 1, **narrowed)
    more = len(rows) > limit
    rows = rows[:limit]
    names, roles = _names(db), _roles(db)
    return {
        "events": [_shape(r, names, roles) for r in rows],
        "total": count(db, **narrowed),
        "next_before_id": rows[-1]["id"] if more and rows else None,
    }


def filters(db: Session) -> dict[str, Any]:
    """Choices for the screen's filters: areas, actions and people in the history, and roles."""
    actions, actors = actions_and_actors(db)
    names = _names(db)
    areas = sorted({area_of(a) for a in actions})
    return {
        "areas": [{"code": a, "name": area_name(a)} for a in areas],
        "roles": [{"code": c, "name": n} for c, n in role_names(db).items()],
        "actions": [{"code": a, "area": area_of(a), "label": action_label(a)} for a in actions],
        "people": sorted(
            ({"user_id": u, "name": names[u]} for u in actors if u in names),
            key=lambda p: str(p["name"]).lower(),
        ),
    }


def _safe(value: Any) -> str:
    """A cell that a spreadsheet will not run as a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def export_csv(db: Session, principal: Principal, **filters_: Any) -> str:
    rows = search(db, limit=MAX_EXPORT, **_narrowed(db, **filters_))
    names, roles = _names(db), _roles(db)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(
        [
            "When (India time)",
            "Who",
            "Role",
            "Area",
            "What",
            "Reference",
            "Detail",
            "Record type",
            "Record id",
        ]
    )
    for row in rows:
        e = _shape(row, names, roles)
        who = e["who"]["name"] or "Outside the company"
        writer.writerow(
            [
                _safe(e["occurred_at"].astimezone(IST).strftime("%d %b %Y %H:%M:%S")),
                _safe(who),
                _safe(e["who"]["role"]),
                _safe(e["area_name"]),
                _safe(e["action_label"]),
                _safe(e["reference"]),
                _safe(e["detail"]),
                _safe(e["subject_type"]),
                _safe(e["subject_id"]),
            ]
        )
    record(
        db,
        org_id=principal.org_id,
        action="history.exported",
        actor_user_id=principal.user_id,
        actor_org_id=principal.org_id,
        data={
            "rows": len(rows),
            "filters": {k: str(v) for k, v in filters_.items() if v is not None},
        },
    )
    return out.getvalue()
