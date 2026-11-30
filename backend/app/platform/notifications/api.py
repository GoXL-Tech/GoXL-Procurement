"""Notification Center endpoints (screen 4 of Savitri's set): one person's own inbox.

Every route works on the signed-in person's alerts only. There is no endpoint that creates
an alert: other back-end modules do that through `notifications.public.notify`.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query

from app.core.http import ContextDep
from app.platform.notifications import service

router = APIRouter(tags=["notifications"])

Limit = Annotated[int, Query(ge=1, le=service.MAX_LIMIT)]


@router.get("/notifications")
def list_notifications(
    ctx: ContextDep,
    unread_only: bool = False,
    limit: Limit = service.DEFAULT_LIMIT,
    before: Annotated[dt.datetime | None, Query()] = None,
    before_id: Annotated[uuid.UUID | None, Query()] = None,
) -> dict[str, Any]:
    """My alerts, newest first. Pass back the `next` values for the following page."""
    return service.inbox(
        ctx.db,
        ctx.principal,
        unread_only=unread_only,
        limit=limit,
        before=before,
        before_id=before_id,
    )


@router.get("/notifications/summary")
def summary(ctx: ContextDep) -> dict[str, int]:
    """How many alerts I have, and how many I have not read (for the bell badge)."""
    return service.summary(ctx.db, ctx.principal)


@router.post("/notifications/read-all")
def read_all(ctx: ContextDep) -> dict[str, int]:
    """Mark everything in my inbox as read."""
    return {"marked": service.mark_all_read(ctx.db, ctx.principal)}


@router.post("/notifications/{notification_id}/read")
def read_one(notification_id: uuid.UUID, ctx: ContextDep) -> dict[str, Any]:
    """Mark one of my alerts as read. Somebody else's alert answers 404."""
    view = service.mark_read(ctx.db, ctx.principal, notification_id)
    if view is None:
        raise HTTPException(status_code=404, detail="Not found")
    return view
