"""Notification Center: writing an alert, and one person's own inbox.

Two sides:

* `create` is used only by other back-end modules (through `public.notify`). It checks the
  company, the person and the sending module before a row is written.
* `inbox`, `summary`, `mark_read` and `mark_all_read` serve the signed-in person and
  always filter by that person, on top of the database's own row-level security.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from typing import Any, cast

from sqlalchemy import CursorResult, text
from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.platform.identity.public import user_status
from app.platform.notifications import ports

KINDS = ("info", "action", "alert")
MAX_LIMIT = 50
DEFAULT_LIMIT = 20

# Lengths must match the columns in migration 0001.
LIMITS = {
    "source_module": 64,
    "event_type": 80,
    "title": 200,
    "body": 2000,
    "subject_type": 64,
    "subject_id": 64,
    "link_path": 300,
    "dedupe_key": 200,
}

FIELDS = (
    "id, source_module, event_type, kind, title, body, subject_type, subject_id,"
    " link_path, dedupe_key, created_at, read_at"
)


class InvalidNotification(ValueError):
    """The sending module asked for something that must never be stored."""


def _text(name: str, value: str | None, *, required: bool = False) -> str | None:
    if value is None or value.strip() == "":
        if required:
            raise InvalidNotification(f"{name} is required")
        return None
    cleaned = value.strip()
    if len(cleaned) > LIMITS[name]:
        raise InvalidNotification(f"{name} is longer than {LIMITS[name]} characters")
    return cleaned


def _known_module(source_module: str) -> str:
    """The sender must name itself, and must be a module that is really installed."""
    name = _text("source_module", source_module, required=True)
    assert name is not None
    from app.core.registry_state import get_registry

    try:
        registry = get_registry()
    except RuntimeError:  # no application built (a script or a unit test)
        return name
    if name not in registry.modules:
        raise InvalidNotification(f"unknown source module {name!r}")
    return name


def create(
    db: Session,
    *,
    org_id: uuid.UUID,
    recipient_user_id: uuid.UUID,
    source_module: str,
    event_type: str,
    title: str,
    body: str = "",
    kind: str = "info",
    subject_type: str | None = None,
    subject_id: str | None = None,
    link_path: str | None = None,
    dedupe_key: str | None = None,
) -> uuid.UUID | None:
    """Store one alert. Returns its id, or None if `dedupe_key` was already used.

    Three checks before anything is written, so one company can never alert another
    company's people:

    1. `org_id` must be the company of the transaction we are already in;
    2. the person must be a user of that company (looked up under row-level security);
    3. the sending module must be installed.
    """
    current = db.scalar(text("SELECT app_current_org()"))
    if current is None or uuid.UUID(str(current)) != org_id:
        raise InvalidNotification("org_id is not the company of this transaction")
    if kind not in KINDS:
        raise InvalidNotification(f"kind must be one of {', '.join(KINDS)}")
    if user_status(db, recipient_user_id) is None:
        raise InvalidNotification("the recipient is not a user of this company")

    # No RETURNING clause: under row-level security, RETURNING also needs read access, and
    # the sender is not the recipient, so it may not read the row it just wrote.
    new_id = uuid.uuid4()
    result = db.execute(
        text(
            "INSERT INTO notifications (id, org_id, recipient_user_id, source_module,"
            " event_type, kind, title, body, subject_type, subject_id, link_path, dedupe_key)"
            " VALUES (:id, :org, :user, :module, :event, :kind, :title, :body, :stype, :sid,"
            " :link, :dedupe) ON CONFLICT DO NOTHING"
        ),
        {
            "id": new_id,
            "org": org_id,
            "user": recipient_user_id,
            "module": _known_module(source_module),
            "event": _text("event_type", event_type, required=True),
            "kind": kind,
            "title": _text("title", title, required=True),
            "body": _text("body", body) or "",
            "stype": _text("subject_type", subject_type),
            "sid": _text("subject_id", subject_id),
            "link": _text("link_path", link_path),
            "dedupe": _text("dedupe_key", dedupe_key),
        },
    )
    written = cast("CursorResult[Any]", result).rowcount
    return new_id if written else None


# -- the signed-in person's own inbox ---------------------------------------------------


def _view(row: Any) -> dict[str, Any]:
    """One alert as the front end sees it. `row` is a database row mapping."""
    return {
        "id": str(row["id"]),
        "source_module": row["source_module"],
        "event_type": row["event_type"],
        "kind": row["kind"],
        "title": row["title"],
        "body": row["body"],
        "subject_type": row["subject_type"],
        "subject_id": row["subject_id"],
        "link_path": row["link_path"],
        "created_at": row["created_at"],
        "read_at": row["read_at"],
        "read": row["read_at"] is not None,
    }


def inbox(
    db: Session,
    principal: Principal,
    *,
    unread_only: bool = False,
    limit: int = DEFAULT_LIMIT,
    before: dt.datetime | None = None,
    before_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Newest first, in pages. `next` carries the cursor for the page after this one."""
    size = max(1, min(limit, MAX_LIMIT))
    cursor = before is not None and before_id is not None
    rows = (
        db.execute(
            text(
                f"SELECT {FIELDS} FROM notifications"  # noqa: S608 - fixed column list
                " WHERE org_id = app_current_org() AND recipient_user_id = :me"
                " AND (NOT :unread OR read_at IS NULL)"
                " AND (NOT :cursor OR (created_at, id)"
                "      < (CAST(:before AS timestamptz), CAST(:before_id AS uuid)))"
                " ORDER BY created_at DESC, id DESC LIMIT :limit"
            ),
            {
                "me": principal.user_id,
                "unread": unread_only,
                "cursor": cursor,
                "before": before,
                "before_id": before_id,
                "limit": size + 1,
            },
        )
        .mappings()
        .all()
    )
    more = len(rows) > size
    done = _finished(db, rows[:size])
    items = [{**_view(r), "finished": r["id"] in done} for r in rows[:size]]
    last = rows[size - 1] if more else None
    return {
        "items": items,
        "unread": unread_count(db, principal),
        "next": (
            {"before": last["created_at"], "before_id": str(last["id"])}
            if last is not None
            else None
        ),
    }


def _finished(db: Session, rows: Sequence[Any]) -> set[uuid.UUID]:
    """The alerts whose action has been taken since, by whoever took it."""
    by_module: dict[str, dict[str, uuid.UUID]] = {}
    for r in rows:
        if r["kind"] != "info" and r["dedupe_key"]:
            by_module.setdefault(r["source_module"], {})[r["dedupe_key"]] = r["id"]
    return {
        keys[key]
        for module, keys in by_module.items()
        for key in ports.finished(db, module, list(keys))
    }


def unread_count(db: Session, principal: Principal) -> int:
    count = db.scalar(
        text(
            "SELECT count(*) FROM notifications WHERE org_id = app_current_org()"
            " AND recipient_user_id = :me AND read_at IS NULL"
        ),
        {"me": principal.user_id},
    )
    return int(count or 0)


def summary(db: Session, principal: Principal) -> dict[str, int]:
    row = db.execute(
        text(
            "SELECT count(*) AS total, count(*) FILTER (WHERE read_at IS NULL) AS unread"
            " FROM notifications WHERE org_id = app_current_org() AND recipient_user_id = :me"
        ),
        {"me": principal.user_id},
    ).one()
    return {"total": int(row.total), "unread": int(row.unread)}


def mark_read(
    db: Session, principal: Principal, notification_id: uuid.UUID
) -> dict[str, Any] | None:
    """Mark one alert as read. None if it is not this person's alert (answered as 404).

    Marking an alert that is already read changes nothing and is not an error.
    """
    current = (
        db.execute(
            text(
                f"SELECT {FIELDS} FROM notifications WHERE id = :id"  # noqa: S608 - fixed
                " AND org_id = app_current_org() AND recipient_user_id = :me"
            ),
            {"id": notification_id, "me": principal.user_id},
        )
        .mappings()
        .first()
    )
    if current is None:
        return None
    if current["read_at"] is not None:
        return _view(current)
    row = (
        db.execute(
            text(
                "UPDATE notifications SET read_at = now() WHERE id = :id"  # noqa: S608
                " AND recipient_user_id = :me AND read_at IS NULL"
                f" RETURNING {FIELDS}"
            ),
            {"id": notification_id, "me": principal.user_id},
        )
        .mappings()
        .first()
    )
    return _view(row) if row is not None else _view(current)


def mark_all_read(db: Session, principal: Principal) -> int:
    """Mark every unread alert of this person as read. Returns how many changed."""
    marked = db.execute(
        text(
            "UPDATE notifications SET read_at = now() WHERE org_id = app_current_org()"
            " AND recipient_user_id = :me AND read_at IS NULL RETURNING id"
        ),
        {"me": principal.user_id},
    ).all()
    return len(marked)
