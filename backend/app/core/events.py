"""Domain events via the transactional outbox (ADR-0010).

`publish` writes the event in the caller's transaction, so an event exists if and only if
the change that caused it was committed. A relay that delivers events to consumers is a
later work package; consumers must be idempotent (keyed by outbox id).

This runs as the application role, so the outbox's INSERT policy accepts only an event
whose organisation is the writing session's own. That is almost always right, and it is
why a **vendor** session cannot publish for the buying company whose record it just
changed. The one way across is the `outbox_publish_on_behalf` SQL function (core migration
0003), which is callable only from inside a module's own `SECURITY DEFINER` function and
never from here — see that migration for why the grant is left off.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session


def publish(
    db: Session,
    *,
    org_id: uuid.UUID,
    module: str,
    event_type: str,
    version: int,
    payload: dict[str, Any],
) -> int:
    event_id = db.scalar(
        text(
            "INSERT INTO outbox_events (org_id, module, event_type, event_version, payload)"
            " VALUES (:org, :module, :type, :version, CAST(:payload AS jsonb)) RETURNING id"
        ),
        {
            "org": org_id,
            "module": module,
            "type": event_type,
            "version": version,
            "payload": json.dumps(payload),
        },
    )
    assert isinstance(event_id, int)
    return event_id
