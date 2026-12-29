"""Notification Center endpoints (screen 4 of Savitri's set).

Two parts:

* one person's own inbox — every route works on the signed-in person's alerts only, and
  there is no endpoint that creates an alert (other back-end modules do that through
  `notifications.public.notify`);
* the company's reminder rules (the Rules tab) — everybody in the company may read them, so
  people can see which reminders they will get; only `notifications.setup` may change them;
* the upcoming events that need a reminder, and sending them — reading is open to the
  company, sending needs `notifications.send`. Only in-app reminders are really delivered;
* the Sent Log and the dashboard counters — read-only, open to the company.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.core.errors import Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.platform.notifications import company_reminders as _company_reminders  # noqa: F401
from app.platform.notifications import delivery, events, rules, service
from app.platform.notifications import negotiation_alerts as _negotiation_alerts  # noqa: F401
from app.platform.notifications import vendor_expiry_job as _vendor_expiry_job  # noqa: F401

router = APIRouter(tags=["notifications"])

Limit = Annotated[int, Query(ge=1, le=service.MAX_LIMIT)]
DeliveryStatus = Literal["sent", "pending_provider", "failed"]
ChannelName = Literal["inapp", "email", "sms", "whatsapp"]
RecipientKind = Literal["user", "role", "vendor"]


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


def _sender(ctx: ContextDep) -> RequestContext:
    _buyer(ctx)
    if "notifications.send" not in ctx.principal.permissions:
        raise Forbidden()
    return ctx


BuyerCtx = Annotated[RequestContext, Depends(_buyer)]
SetupCtx = Annotated[RequestContext, Depends(_setup)]
SenderCtx = Annotated[RequestContext, Depends(_sender)]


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


# -- upcoming events and sending reminders ----------------------------------------------


class SendIn(BaseModel):
    """Which reminders to send. Nothing given means every event that needs one."""

    model_config = {"extra": "forbid"}

    keys: list[Annotated[str, Field(max_length=200)]] | None = Field(default=None, max_length=200)
    kinds: list[str] | None = Field(default=None, max_length=20)


@router.get("/notifications/events")
def upcoming_events(
    ctx: BuyerCtx, kind: Annotated[list[str] | None, Query()] = None
) -> list[dict[str, Any]]:
    """Everything that needs a reminder now: title, message, who it is for, priority, due
    date, project, reference and the channels the company allows. Read-only.

    Event types the company switched off in its rules are not listed.
    """
    return events.upcoming(ctx.db, ctx.principal, kinds=kind)


@router.get("/notifications/events/summary")
def events_summary(ctx: BuyerCtx) -> dict[str, Any]:
    """Counts for the tiles: in total, per event type and per priority.

    `event_types_without_a_source` lists the event types whose module is not built yet.
    """
    return events.summary(ctx.db, ctx.principal)


@router.get("/notifications/channels")
def channels(ctx: BuyerCtx) -> list[dict[str, Any]]:
    """What each channel can really do. `delivers` is true only for the in-app inbox."""
    return delivery.channel_status()


@router.post("/notifications/events/send")
def send_reminders(body: SendIn, ctx: SenderCtx) -> dict[str, Any]:
    """Send reminders now. Needs `notifications.send`.

    In-app reminders land in people's inboxes. E-mail, SMS and WhatsApp are recorded as
    `pending_provider`: no provider is connected, so nothing is sent on them. Asking twice
    on the same day sends nothing again; a reminder that failed is tried again.
    """
    return delivery.send(ctx.db, ctx.principal, keys=body.keys, kinds=body.kinds)


@router.get("/notifications/deliveries")
def delivery_log(
    ctx: BuyerCtx,
    limit: Annotated[int, Query(ge=1, le=200)] = delivery.LOG_LIMIT,
    status: DeliveryStatus | None = None,
    kind: Annotated[list[str] | None, Query()] = None,
    channel: ChannelName | None = None,
    recipient_kind: RecipientKind | None = None,
    reference: Annotated[str | None, Query(max_length=64)] = None,
    date_from: Annotated[dt.date | None, Query()] = None,
    date_to: Annotated[dt.date | None, Query()] = None,
    before: Annotated[dt.datetime | None, Query()] = None,
    before_id: Annotated[uuid.UUID | None, Query()] = None,
) -> dict[str, Any]:
    """The Sent Log: date and time, event type and title, recipient, channel, the message,
    what really happened and why it failed, newest first.

    `delivered` is true only for a reminder that really went out. `status` is `sent`,
    `pending_provider` (the company wants that channel but no provider is connected, so
    nothing was sent) or `failed` (with `failure_reason`). Pass back the `next` values for
    the following page; `counters` carries the same totals as the dashboard.
    """
    unknown = sorted(set(kind or []) - set(rules.EVENTS))
    if unknown:
        raise HTTPException(422, f"unknown event type: {', '.join(unknown)}")
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "date_from is after date_to")
    return delivery.log(
        ctx.db,
        ctx.principal,
        limit=limit,
        status=status,
        kinds=kind,
        channel=channel,
        recipient_kind=recipient_kind,
        reference=reference,
        date_from=date_from,
        date_to=date_to,
        before=before,
        before_id=before_id,
    )


@router.get("/notifications/dashboard")
def dashboard(ctx: BuyerCtx) -> dict[str, Any]:
    """The tiles at the top of the Notification Center, in one call: how many events need a
    reminder (and how many are high priority), how many reminders really went out today and
    in total, and whether automatic reminders are switched on **and** actually running.

    Reminders waiting for a provider or that failed are reported in `not_delivered` and are
    never counted as sent.
    """
    return delivery.dashboard(ctx.db, ctx.principal)
