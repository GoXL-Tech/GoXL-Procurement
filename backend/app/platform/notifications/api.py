"""Notification Center endpoints (screen 4 of Savitri's set).

Two parts:

* one person's own inbox — every route works on the signed-in person's alerts only, and
  there is no endpoint that creates an alert (other back-end modules do that through
  `notifications.public.notify`);
* the company's reminder rules (the Rules tab) — everybody in the company may read them, so
  people can see which reminders they will get; only `notifications.setup` may change them.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.core.errors import Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.platform.notifications import rules, service

router = APIRouter(tags=["notifications"])

Limit = Annotated[int, Query(ge=1, le=service.MAX_LIMIT)]


def _buyer(ctx: ContextDep) -> RequestContext:
    """Reminder rules are a buyer company's settings."""
    if ctx.principal.org_kind is not OrgKind.BUYER:
        raise Forbidden()
    return ctx


def _setup(ctx: ContextDep) -> RequestContext:
    _buyer(ctx)
    if "notifications.setup" not in ctx.principal.permissions:
        raise Forbidden()
    return ctx


BuyerCtx = Annotated[RequestContext, Depends(_buyer)]
SetupCtx = Annotated[RequestContext, Depends(_setup)]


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


# -- the company's reminder rules (Rules tab) -------------------------------------------


class RulesIn(BaseModel):
    """Only the parts that are sent change; anything left out keeps its current value."""

    model_config = {"extra": "forbid"}

    events: dict[str, bool] | None = None
    channels: dict[str, bool] | None = None
    lead_days: dict[str, int] | None = None
    auto_scan: bool | None = None


@router.get("/notifications/rules")
def get_rules(ctx: BuyerCtx) -> dict[str, Any]:
    """The rules in force: what the company saved, or the reference defaults.

    `source` says which of the two, and `updated_at` / `updated_by` say who saved them.
    """
    return rules.effective(ctx.db, ctx.principal.org_id)


@router.get("/notifications/rules/options")
def rule_options(ctx: BuyerCtx) -> dict[str, Any]:
    """What the Rules tab may offer: the event types, channels and lead times, with labels.

    `channels[].delivers` is false for e-mail, SMS and WhatsApp: the choice is stored, but
    nothing is sent on those channels yet.
    """
    return rules.options()


@router.put("/notifications/rules")
def put_rules(body: RulesIn, ctx: SetupCtx) -> dict[str, Any]:
    """Change the company's rules. Needs `notifications.setup` (a Super Admin holds it)."""
    try:
        return rules.save(
            ctx.db,
            ctx.principal,
            events=body.events,
            channels=body.channels,
            lead_days=body.lead_days,
            auto_scan=body.auto_scan,
        )
    except rules.InvalidRules as exc:
        raise HTTPException(422, str(exc)) from exc
