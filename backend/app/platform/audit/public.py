"""Public interface of the audit module. Writes happen in the caller's transaction."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session


def record(
    db: Session,
    *,
    org_id: uuid.UUID,
    action: str,
    actor_user_id: uuid.UUID | None = None,
    actor_org_id: uuid.UUID | None = None,
    subject_type: str | None = None,
    subject_id: str | None = None,
    data: dict[str, Any] | None = None,
) -> None:
    """Append one audit event. `org_id` is the organisation whose data was affected.

    No RETURNING clause: under RLS, RETURNING also requires read access, and the platform
    context may write events about an organisation without being able to read them.
    """
    db.execute(
        text(
            "INSERT INTO audit_events"
            " (org_id, actor_user_id, actor_org_id, action, subject_type, subject_id, data)"
            " VALUES (:org, :user, :actor_org, :action, :stype, :sid, CAST(:data AS jsonb))"
        ),
        {
            "org": org_id,
            "user": actor_user_id,
            "actor_org": actor_org_id,
            "action": action,
            "stype": subject_type,
            "sid": subject_id,
            "data": json.dumps(data or {}),
        },
    )


def search(
    db: Session,
    *,
    actor_user_id: uuid.UUID | None = None,
    action_prefix: str | None = None,
    action: str | None = None,
    subject_type: str | None = None,
    subject_id: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    before_id: int | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Events of the organisation in the current tenant context (RLS), newest first.
    `since` is inclusive, `until` exclusive; `before_id` continues a previous page."""
    rows = db.execute(
        text(
            "SELECT id, org_id, actor_user_id, actor_org_id, action, subject_type, subject_id,"
            " data, occurred_at FROM audit_events WHERE org_id = app_current_org()"
            " AND (CAST(:u AS uuid) IS NULL OR actor_user_id = :u)"
            " AND (CAST(:p AS text) IS NULL OR action LIKE :p || '.%')"
            " AND (CAST(:a AS text) IS NULL OR action = :a)"
            " AND (CAST(:st AS text) IS NULL OR subject_type = :st)"
            " AND (CAST(:si AS text) IS NULL OR subject_id = :si)"
            " AND (CAST(:since AS timestamptz) IS NULL OR occurred_at >= :since)"
            " AND (CAST(:until AS timestamptz) IS NULL OR occurred_at < :until)"
            " AND (CAST(:b AS bigint) IS NULL OR id < :b)"
            " ORDER BY id DESC LIMIT :lim"
        ),
        {
            "u": actor_user_id,
            "p": action_prefix,
            "a": action,
            "st": subject_type,
            "si": subject_id,
            "since": since,
            "until": until,
            "b": before_id,
            "lim": max(1, min(limit, 10_000)),
        },
    ).mappings()
    return [dict(r) for r in rows]


def actions_and_actors(db: Session) -> tuple[list[str], list[uuid.UUID]]:
    """The distinct action names and acting users in the organisation's history."""
    actions = list(
        db.scalars(
            text(
                "SELECT DISTINCT action FROM audit_events WHERE org_id = app_current_org()"
                " ORDER BY action"
            )
        )
    )
    actors = list(
        db.scalars(
            text(
                "SELECT DISTINCT actor_user_id FROM audit_events WHERE org_id = app_current_org()"
                " AND actor_user_id IS NOT NULL"
            )
        )
    )
    return actions, actors
