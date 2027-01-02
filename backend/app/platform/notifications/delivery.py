"""Sending a reminder, and the record of what happened.

What this module promises and what it does not:

* **In-app** reminders are really delivered — they become Phase 1 inbox rows, so the status
  `sent` is true.
* **E-mail, SMS and WhatsApp** have no provider connected (decision D07 is open), so
  nothing leaves the system and the status is `pending_provider`. The system never says a
  message was delivered on those channels.
* `send` is a person with `notifications.send` asking for it. `send_automatically` is the
  same pipeline run by the system for one company (`company_reminders`).

The Sent Log and the dashboard counters read the same table, so a reminder is counted as
sent only when it really was: a reminder waiting for a provider, or one that failed, is
never added to "sent today" or "total sent".

Every attempt is written to `notification_deliveries`, one row per reminder, per recipient,
per channel, per day. That single row is what stops a second send on the same day and is
what a retry updates, so retrying is always safe.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, cast

from sqlalchemy import CursorResult, text
from sqlalchemy.orm import Session

from app.core.principal import Principal, SystemPrincipal
from app.platform.access.public import role_holders
from app.platform.audit.public import record
from app.platform.notifications import events as ev
from app.platform.notifications import rules, service
from app.platform.notifications.clock import BUSINESS_TIMEZONE, business_day
from app.platform.notifications.rules import CHANNELS
from app.platform.notifications.rules import EVENTS as EVENT_LABELS
from app.platform.notifications.vendor_inbox import tell_vendor

SENT = "sent"
PENDING_PROVIDER = "pending_provider"
FAILED = "failed"
MAX_ATTEMPTS = 3
LOG_LIMIT = 50

FIELDS = (
    "id, event_kind, event_key, recipient_kind, recipient_id, recipient_name, channel,"
    " status, notification_id, attempts, last_error, title, message, priority, project,"
    " reference, sent_on, requested_by, created_at, updated_at"
)

# Who a reminder is sent by: a signed-in person, or the system with no person at all.
Actor = Principal | SystemPrincipal


@dataclass(frozen=True, slots=True)
class ChannelResult:
    status: str
    error: str | None = None
    notification_id: uuid.UUID | None = None


class Channel(Protocol):
    """A way of reaching somebody. `inapp` is the only one that works today.

    A real e-mail / SMS / WhatsApp provider is added by writing one of these and putting it
    in `CHANNEL_PORTS`; nothing else in the Notification Center has to change.
    """

    name: str

    def deliver(
        self,
        db: Session,
        principal: Actor,
        event: ev.ReminderEvent,
        recipient: ev.Recipient,
        user_id: uuid.UUID | None,
    ) -> ChannelResult: ...


class InAppChannel:
    """Writes the reminder into the person's Phase 1 inbox. Real delivery."""

    name = "inapp"

    def deliver(
        self,
        db: Session,
        principal: Actor,
        event: ev.ReminderEvent,
        recipient: ev.Recipient,
        user_id: uuid.UUID | None,
    ) -> ChannelResult:
        if recipient.kind == "vendor":
            refused = tell_vendor(db, principal, event, recipient.id)
            return ChannelResult(FAILED, error=refused) if refused else ChannelResult(SENT)
        if user_id is None:
            return ChannelResult(FAILED, error="no person of this company to send it to")
        body = event.message[:2000]
        if event.project and event.project not in body:
            # The inbox has no project of its own. Colleagues only: a vendor was told above.
            body = f"{body[:1900]}\nProject: {event.project[:64]}"
        try:
            new_id = service.create(
                db,
                org_id=principal.org_id,
                recipient_user_id=user_id,
                source_module="notifications",
                event_type=event.kind,
                title=event.title[:200],
                body=body,
                kind="action" if event.priority == "high" else "info",
                subject_type=event.kind,
                subject_id=(event.reference or event.key)[:64],
                link_path=event.link_path,
                dedupe_key=f"{event.key}:{business_day().isoformat()}"[:200],
            )
        except service.InvalidNotification as exc:
            return ChannelResult(FAILED, error=str(exc)[:300])
        if new_id is None:
            # The same reminder is already in this person's inbox today.
            return ChannelResult(SENT, error=None, notification_id=None)
        return ChannelResult(SENT, notification_id=new_id)


class NoProviderChannel:
    """E-mail, SMS, WhatsApp: the company asked for it, but nothing is connected yet."""

    def __init__(self, name: str) -> None:
        self.name = name

    def deliver(
        self,
        db: Session,
        principal: Actor,
        event: ev.ReminderEvent,
        recipient: ev.Recipient,
        user_id: uuid.UUID | None,
    ) -> ChannelResult:
        return ChannelResult(
            PENDING_PROVIDER, error=f"no {self.name} provider is connected; nothing was sent"
        )


CHANNEL_PORTS: dict[str, Channel] = {
    "inapp": InAppChannel(),
    **{name: NoProviderChannel(name) for name in CHANNELS if name != "inapp"},
}


def channel_status() -> list[dict[str, Any]]:
    """What each channel can really do today — shown to the front end so it cannot
    claim a message was delivered when it was not."""
    return [
        {
            "id": name,
            "label": CHANNELS[name],
            "delivers": isinstance(port, InAppChannel),
            "provider": "in-app inbox" if isinstance(port, InAppChannel) else None,
        }
        for name, port in CHANNEL_PORTS.items()
    ]


# -- recipients -------------------------------------------------------------------------


def _people(db: Session, recipient: ev.Recipient) -> list[uuid.UUID]:
    """The people of this company behind a recipient. A vendor has none here: its own team
    is told through `vendor_inbox`."""
    if recipient.kind == "user":
        try:
            return [uuid.UUID(recipient.id)]
        except ValueError:
            return []
    if recipient.kind == "role":
        return list(role_holders(db, recipient.id))
    return []  # a vendor organisation has no inbox inside this company


# -- sending ----------------------------------------------------------------------------


def _existing(
    db: Session, event_key: str, recipient: ev.Recipient, channel: str, today: dt.date
) -> Any:
    return db.execute(
        text(
            "SELECT id, status, attempts FROM notification_deliveries"
            " WHERE org_id = app_current_org() AND event_key = :k AND recipient_kind = :rk"
            " AND recipient_id = :ri AND channel = :c AND sent_on = :d"
        ),
        {"k": event_key, "rk": recipient.kind, "ri": recipient.id, "c": channel, "d": today},
    ).first()


def _write(
    db: Session,
    principal: Actor,
    event: ev.ReminderEvent,
    recipient: ev.Recipient,
    channel: str,
    result: ChannelResult,
    *,
    today: dt.date,
    existing_id: uuid.UUID | None = None,
    attempts: int = 1,
) -> bool:
    """Record the attempt. False when somebody else recorded the same reminder at the same
    moment (a person pressing Send while the automatic run is going)."""
    if existing_id is not None:
        db.execute(
            text(
                "UPDATE notification_deliveries SET status = :s, last_error = :e,"
                " attempts = :a, notification_id = :n, updated_at = now() WHERE id = :id"
            ),
            {
                "s": result.status,
                "e": result.error,
                "a": attempts,
                "n": result.notification_id,
                "id": existing_id,
            },
        )
        return True
    inserted = db.execute(
        text(
            "INSERT INTO notification_deliveries (id, org_id, event_kind, event_key,"
            " recipient_kind, recipient_id, recipient_name, channel, status, notification_id,"
            " attempts, last_error, title, message, priority, project, reference, sent_on,"
            " requested_by)"
            " VALUES (:id, :o, :kind, :key, :rk, :ri, :rn, :c, :s, :n, :a, :e, :t, :msg, :p,"
            " :proj, :ref, :d, :by) ON CONFLICT DO NOTHING"
        ),
        {
            "id": uuid.uuid4(),
            "o": principal.org_id,
            "kind": event.kind,
            "key": event.key[:200],
            "rk": recipient.kind,
            "ri": recipient.id[:64],
            "rn": (recipient.name or None) and recipient.name[:200],
            "c": channel,
            "s": result.status,
            "n": result.notification_id,
            "a": attempts,
            "e": result.error,
            "t": event.title[:200],
            "msg": event.message[:2000],
            "p": event.priority,
            "proj": (event.project or None) and event.project[:64],
            "ref": (event.reference or None) and event.reference[:64],
            "d": today,
            # Empty means the system sent it. Never a made-up person.
            "by": principal.user_id if isinstance(principal, Principal) else None,
        },
    )
    return bool(cast("CursorResult[Any]", inserted).rowcount)


def _deliver_one(
    db: Session,
    principal: Actor,
    event: ev.ReminderEvent,
    recipient: ev.Recipient,
    channel: str,
    today: dt.date,
    counts: dict[str, int],
) -> None:
    row = _existing(db, event.key, recipient, channel, today)
    if row is not None and row.status != FAILED:
        counts["skipped"] += 1  # already dealt with today: never send twice
        return
    if row is not None and row.attempts >= MAX_ATTEMPTS:
        counts["exhausted"] += 1  # tried enough times; a person must look at it
        return

    port = CHANNEL_PORTS[channel]
    people: list[uuid.UUID | None] = list(_people(db, recipient)) if channel == "inapp" else [None]
    tries = [port.deliver(db, principal, event, recipient, who) for who in people or [None]]
    # A role with several people counts as reached if it reached at least one of them.
    sent_tries = [t for t in tries if t.status == SENT]
    if sent_tries:
        only = sent_tries[0].notification_id if len(sent_tries) == 1 else None
        result = ChannelResult(SENT, notification_id=only)
    elif any(t.status == PENDING_PROVIDER for t in tries):
        result = next(t for t in tries if t.status == PENDING_PROVIDER)
    else:
        result = tries[0]
    written = _write(
        db,
        principal,
        event,
        recipient,
        channel,
        result,
        today=today,
        existing_id=row.id if row is not None else None,
        attempts=(row.attempts + 1) if row is not None else 1,
    )
    counts[result.status if written else "skipped"] += 1


def _deliver_all(
    db: Session,
    principal: Actor,
    chosen: Sequence[tuple[ev.ReminderEvent, tuple[str, ...]]],
    today: dt.date,
) -> dict[str, int]:
    counts = {SENT: 0, PENDING_PROVIDER: 0, FAILED: 0, "skipped": 0, "exhausted": 0}
    for event, channels in chosen:
        for recipient in event.recipients:
            for channel in channels:
                _deliver_one(db, principal, event, recipient, channel, today, counts)
    return counts


def send_automatically(
    db: Session, system: SystemPrincipal, *, modules: Collection[str]
) -> dict[str, int]:
    """Send everything due for one company, with no person asking.

    The same rules, channels, once-a-day key and attempt limit as `send`. `modules` are the
    ones the company is licensed for. The history entry names no actor and says it was
    automatic; a run that found nothing new to do writes none.
    """
    today = business_day()
    chosen = ev.collect(db, system, modules=modules)
    counts = _deliver_all(db, system, chosen, today)
    if counts[SENT] or counts[PENDING_PROVIDER] or counts[FAILED]:
        record(
            db,
            org_id=system.org_id,
            action="notifications.reminders_sent",
            subject_type="reminder_batch",
            subject_id=today.isoformat(),
            data={"events": len(chosen), "counts": counts, "automatic": True},
        )
    return counts


def send(
    db: Session,
    principal: Principal,
    *,
    keys: list[str] | None = None,
    kinds: list[str] | None = None,
) -> dict[str, Any]:
    """Send the reminders a person asked for (all of them, or only the given keys).

    The caller must hold `notifications.send` (checked in `api.py`). Sending the same
    reminder again on the same day does nothing; a reminder that failed is tried again, up
    to three attempts in all.
    """
    today = business_day()
    asked = set(keys or [])
    chosen = [
        (event, channels)
        for event, channels in ev.collect(db, principal, kinds=kinds)
        if not asked or event.key in asked
    ]
    counts = _deliver_all(db, principal, chosen, today)

    if any(counts.values()):
        record(
            db,
            org_id=principal.org_id,
            action="notifications.reminders_sent",
            actor_user_id=principal.user_id,
            actor_org_id=principal.org_id,
            subject_type="reminder_batch",
            subject_id=today.isoformat(),
            data={"events": len(chosen), "counts": counts},
        )
    return {
        "events": len(chosen),
        "sent": counts[SENT],
        "pending_provider": counts[PENDING_PROVIDER],
        "failed": counts[FAILED],
        "skipped": counts["skipped"],
        "attempts_exhausted": counts["exhausted"],
        "note": (
            "Only in-app reminders were delivered. E-mail, SMS and WhatsApp have no"
            " provider connected, so those are recorded as pending_provider and nothing"
            " was sent."
        ),
    }


def counters(db: Session, principal: Principal) -> dict[str, int]:
    """How many reminders really went out, in total and on today's business day.

    Only `sent` counts. A reminder waiting for a provider, or one that failed, is never
    counted as sent — the front end shows those separately.
    """
    # The day comes from the application, not from the database server's own clock, so the
    # count always matches the day each row was stamped with.
    rows = db.execute(
        text(
            "SELECT status, count(*) AS total,"
            " count(*) FILTER (WHERE sent_on = CAST(:today AS date)) AS today"
            " FROM notification_deliveries WHERE org_id = app_current_org() GROUP BY status"
        ),
        {"today": business_day()},
    ).all()
    by_status = {r.status: (int(r.total), int(r.today)) for r in rows}
    total, today = by_status.get(SENT, (0, 0))
    waiting_total, waiting_today = by_status.get(PENDING_PROVIDER, (0, 0))
    failed_total, failed_today = by_status.get(FAILED, (0, 0))
    return {
        "sent_today": today,
        "total_sent": total,
        "pending_provider_today": waiting_today,
        "pending_provider_total": waiting_total,
        "failed_today": failed_today,
        "failed_total": failed_total,
    }


def dashboard(db: Session, principal: Principal) -> dict[str, Any]:
    """The four tiles at the top of the Notification Center, in one call."""
    waiting = ev.summary(db, principal)
    counts = counters(db, principal)
    live = rules.effective(db, principal.org_id)
    return {
        "events_needing_reminders": waiting["total"],
        "high_priority": waiting["by_priority"]["high"],
        "by_priority": waiting["by_priority"],
        "sent_today": counts["sent_today"],
        "total_sent": counts["total_sent"],
        # Never added to the two counts above.
        "not_delivered": {
            "pending_provider_today": counts["pending_provider_today"],
            "pending_provider_total": counts["pending_provider_total"],
            "failed_today": counts["failed_today"],
            "failed_total": counts["failed_total"],
        },
        "automatic_mode": {
            # What the company asked for in its rules...
            "configured": live["auto_scan"],
            # ...and what is scheduled for it (`company_reminders`).
            "running": live["auto_scan"],
            "note": (
                "Reminders that are due are scheduled to go out every day at 9:00 AM India"
                " time. A person can still press send at any time."
                if live["auto_scan"]
                else "Automatic reminders are switched off in the rules: a person has to press"
                " send."
            ),
        },
        # What "today" means in the two counts above.
        "day": {"date": business_day(), "timezone": BUSINESS_TIMEZONE},
        "channels": channel_status(),
        # Event types no module supplies yet: nothing can be found for them.
        "event_types_without_a_source": waiting["event_types_without_a_source"],
    }


def _row(r: Any) -> dict[str, Any]:
    return {
        "id": str(r["id"]),
        "sent_at": r["created_at"],
        "updated_at": r["updated_at"],
        "sent_on": r["sent_on"],
        "event_kind": r["event_kind"],
        "event_label": EVENT_LABELS.get(r["event_kind"], r["event_kind"]),
        "event_key": r["event_key"],
        "title": r["title"],
        "message": r["message"],
        "recipient": {
            "kind": r["recipient_kind"],
            "id": r["recipient_id"],
            "name": r["recipient_name"],
        },
        "channel": r["channel"],
        "status": r["status"],
        "delivered": r["status"] == SENT,
        # last_error is the raw reason; the two fields below say which kind it is.
        "last_error": r["last_error"],
        "failure_reason": r["last_error"] if r["status"] == FAILED else None,
        "waiting_reason": r["last_error"] if r["status"] == PENDING_PROVIDER else None,
        "notification_id": str(r["notification_id"]) if r["notification_id"] else None,
        "attempts": r["attempts"],
        "priority": r["priority"],
        "project": r["project"],
        "reference": r["reference"],
        "requested_by": str(r["requested_by"]) if r["requested_by"] else None,
    }


def log(
    db: Session,
    principal: Principal,
    *,
    limit: int = LOG_LIMIT,
    status: str | None = None,
    kinds: Sequence[str] | None = None,
    channel: str | None = None,
    recipient_kind: str | None = None,
    reference: str | None = None,
    date_from: dt.date | None = None,
    date_to: dt.date | None = None,
    before: dt.datetime | None = None,
    before_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """The Sent Log: what was sent, to whom, on which channel, and what came of it.

    Newest first, in pages. `next` carries the cursor for the page after this one. Every
    filter is optional; unknown filter values are refused by the caller (`api.py`).
    """
    size = max(1, min(limit, 200))
    cursor = before is not None and before_id is not None
    rows = (
        db.execute(
            text(
                f"SELECT {FIELDS} FROM notification_deliveries"  # noqa: S608 - fixed columns
                " WHERE org_id = app_current_org()"
                " AND (CAST(:status AS varchar) IS NULL OR status = :status)"
                " AND (CAST(:kinds AS varchar[]) IS NULL"
                "      OR event_kind = ANY(CAST(:kinds AS varchar[])))"
                " AND (CAST(:channel AS varchar) IS NULL OR channel = :channel)"
                " AND (CAST(:rk AS varchar) IS NULL OR recipient_kind = :rk)"
                " AND (CAST(:ref AS varchar) IS NULL OR reference = :ref)"
                " AND (CAST(:d_from AS date) IS NULL OR sent_on >= CAST(:d_from AS date))"
                " AND (CAST(:d_to AS date) IS NULL OR sent_on <= CAST(:d_to AS date))"
                " AND (NOT :cursor OR (created_at, id)"
                "      < (CAST(:before AS timestamptz), CAST(:before_id AS uuid)))"
                " ORDER BY created_at DESC, id DESC LIMIT :limit"
            ),
            {
                "status": status,
                "kinds": list(kinds) if kinds else None,
                "channel": channel,
                "rk": recipient_kind,
                "ref": reference,
                "d_from": date_from,
                "d_to": date_to,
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
    last = rows[size - 1] if more else None
    return {
        "items": [_row(r) for r in rows[:size]],
        "next": (
            {"before": last["created_at"], "before_id": str(last["id"])}
            if last is not None
            else None
        ),
        "counters": counters(db, principal),
    }
