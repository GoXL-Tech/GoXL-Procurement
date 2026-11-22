"""Public interface of the audit module. Writes happen in the caller's transaction."""

from __future__ import annotations

import json
import uuid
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
