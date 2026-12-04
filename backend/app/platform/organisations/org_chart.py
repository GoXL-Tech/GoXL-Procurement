"""The company's org chart: who is there and who they report to.

Drawn in step 3 of the registration wizard, before anyone has an account, so a row is a
person on paper — a name, a designation, a system role, and a manager. `user_id` links a
row to a real account once that person is invited and stays empty until then.

The whole chart is written in one call, the way the wizard works: a half-saved chart with
a manager pointing at a row that was removed is not a state anyone should see. Rows keep
their ids across a save, so the links survive an edit.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.errors import Conflict
from app.core.principal import Principal
from app.platform.audit.public import record

MAX_ROWS = 500


def chart(db: Session) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT id, full_name, designation, role_code, reports_to, user_id, position"
            " FROM org_chart_entries ORDER BY position, created_at"
        )
    ).all()
    return [
        {
            "id": str(r.id),
            "full_name": r.full_name,
            "designation": r.designation,
            "role_code": r.role_code,
            "reports_to": str(r.reports_to) if r.reports_to else None,
            "user_id": str(r.user_id) if r.user_id else None,
            "position": r.position,
        }
        for r in rows
    ]


def _validate(entries: list[dict[str, Any]]) -> list[uuid.UUID]:
    if len(entries) > MAX_ROWS:
        raise Conflict(f"an org chart holds at most {MAX_ROWS} people")
    ids: list[uuid.UUID] = []
    for entry in entries:
        name = str(entry.get("full_name") or "").strip()
        if not name:
            raise Conflict("every person in the chart needs a name, or remove the row")
        entry["full_name"] = name
        ids.append(uuid.UUID(str(entry["id"])) if entry.get("id") else uuid.uuid4())
    if len(set(ids)) != len(ids):
        raise Conflict("two rows of the chart cannot share an id")
    known = set(ids)
    for entry in entries:
        manager = entry.get("reports_to")
        if manager is not None and uuid.UUID(str(manager)) not in known:
            raise Conflict("a person reports to someone who is not in the chart")
    return ids


def save(db: Session, actor: Principal, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Replace the chart. Validated as a whole first, so a rejected save changes nothing."""
    ids = _validate(entries)
    # Links are set after every row exists, so the order rows arrive in does not matter.
    db.execute(text("UPDATE org_chart_entries SET reports_to = NULL"))
    db.execute(
        text("DELETE FROM org_chart_entries WHERE id <> ALL(CAST(:keep AS uuid[]))"),
        {"keep": [str(i) for i in ids]},
    )
    for position, (entry, entry_id) in enumerate(zip(entries, ids, strict=True)):
        db.execute(
            text(
                "INSERT INTO org_chart_entries (id, org_id, full_name, designation, role_code,"
                " user_id, position) VALUES (:id, :o, :n, :d, :r, :u, :p)"
                " ON CONFLICT (id) DO UPDATE SET full_name = EXCLUDED.full_name,"
                " designation = EXCLUDED.designation, role_code = EXCLUDED.role_code,"
                " user_id = EXCLUDED.user_id, position = EXCLUDED.position,"
                " updated_at = now()"
            ),
            {
                "id": entry_id,
                "o": actor.org_id,
                "n": entry["full_name"],
                "d": entry.get("designation"),
                "r": entry.get("role_code"),
                "u": entry.get("user_id"),
                "p": position,
            },
        )
    try:
        for entry, entry_id in zip(entries, ids, strict=True):
            db.execute(
                text("UPDATE org_chart_entries SET reports_to = :m WHERE id = :id"),
                {"m": entry.get("reports_to"), "id": entry_id},
            )
        db.flush()
    except DBAPIError as exc:
        raise Conflict(_message(exc)) from exc
    record(
        db,
        org_id=actor.org_id,
        action="organisations.org_chart_saved",
        actor_user_id=actor.user_id,
        subject_type="organisation",
        subject_id=str(actor.org_id),
        data={"people": len(entries)},
    )
    return chart(db)


def _message(exc: DBAPIError) -> str:
    diag = getattr(exc.orig, "diag", None)
    detail = str(getattr(diag, "message_primary", None) or exc.orig)
    if "report back to itself" in detail:
        return "the chart would loop: somebody ends up reporting to their own report"
    if "nested too deeply" in detail:
        return "the chart is nested too deeply"
    if "system_roles" in detail:
        return "that designation is not one of the system roles"
    return "the org chart could not be saved"
