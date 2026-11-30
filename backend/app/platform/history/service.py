"""History log (Analytics & Reports): who did what, when, across the company.

Reads the append-only audit log through `audit.public` (this module owns no tables) and
adds plain-English labels and people's names. Only the company's own events are visible
(RLS); people outside the company (e.g. the GoXL platform activating the workspace, or a
vendor) are shown without their names.
"""

from __future__ import annotations

import csv
import io
import uuid
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.platform.audit.public import actions_and_actors, record, search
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


def action_label(action: str) -> str:
    """'vendors.relationship_approved' -> 'Relationship approved'."""
    rest = action.split(".", 1)[1] if "." in action else action
    words = rest.replace("_", " ").strip()
    return words[:1].upper() + words[1:]


def _day_start(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=IST)


def _names(db: Session) -> dict[uuid.UUID, str]:
    return {
        uuid.UUID(str(u["user_id"])): str(u["full_name"] or u["email"] or u["phone"] or "User")
        for u in tenant_users(db)
    }


def _shape(row: dict[str, Any], names: dict[uuid.UUID, str]) -> dict[str, Any]:
    actor = row["actor_user_id"]
    inside = actor is not None and actor in names
    area = area_of(row["action"])
    return {
        "id": row["id"],
        "occurred_at": row["occurred_at"],
        "area": area,
        "area_name": area_name(area),
        "action": row["action"],
        "action_label": action_label(row["action"]),
        "who": {
            "user_id": actor if inside else None,
            "name": names[actor] if inside else ("System" if actor is None else None),
            "outside_company": actor is not None and not inside,
        },
        "subject_type": row["subject_type"],
        "subject_id": row["subject_id"],
        "details": row["data"],
    }


def events(
    db: Session,
    *,
    user_id: uuid.UUID | None = None,
    area: str | None = None,
    action: str | None = None,
    subject_type: str | None = None,
    subject_id: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    before_id: int | None = None,
    limit: int = PAGE,
) -> dict[str, Any]:
    """One page, newest first. Dates are calendar days in India time, both inclusive."""
    limit = max(1, min(limit, MAX_PAGE))
    rows = search(
        db,
        actor_user_id=user_id,
        action_prefix=area,
        action=action,
        subject_type=subject_type,
        subject_id=subject_id,
        since=_day_start(date_from) if date_from else None,
        until=_day_start(date_to + timedelta(days=1)) if date_to else None,
        before_id=before_id,
        limit=limit + 1,
    )
    more = len(rows) > limit
    rows = rows[:limit]
    names = _names(db)
    return {
        "events": [_shape(r, names) for r in rows],
        "next_before_id": rows[-1]["id"] if more and rows else None,
    }


def filters(db: Session) -> dict[str, Any]:
    """Choices for the screen's filters: areas, actions and people in the history."""
    actions, actors = actions_and_actors(db)
    names = _names(db)
    areas = sorted({area_of(a) for a in actions})
    return {
        "areas": [{"code": a, "name": area_name(a)} for a in areas],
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
    rows = search(
        db,
        actor_user_id=filters_.get("user_id"),
        action_prefix=filters_.get("area"),
        action=filters_.get("action"),
        subject_type=filters_.get("subject_type"),
        subject_id=filters_.get("subject_id"),
        since=_day_start(filters_["date_from"]) if filters_.get("date_from") else None,
        until=(
            _day_start(filters_["date_to"] + timedelta(days=1)) if filters_.get("date_to") else None
        ),
        limit=MAX_EXPORT,
    )
    names = _names(db)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["When (India time)", "Who", "Area", "What", "Record type", "Record id"])
    for row in rows:
        e = _shape(row, names)
        who = e["who"]["name"] or "Outside the company"
        writer.writerow(
            [
                _safe(e["occurred_at"].astimezone(IST).strftime("%d %b %Y %H:%M:%S")),
                _safe(who),
                _safe(e["area_name"]),
                _safe(e["action_label"]),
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
