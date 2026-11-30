"""Sending a reminder, and the record of what happened.

What this module promises and what it does not:

* **In-app** reminders are really delivered — they become Phase 1 inbox rows, so the status
  `sent` is true.
* **E-mail, SMS and WhatsApp** have no provider connected (decision D07 is open), so
  nothing leaves the system and the status is `pending_provider`. The system never says a
  message was delivered on those channels.
* Nothing is sent automatically: a person with `notifications.send` asks for it.

Every attempt is written to `notification_deliveries`, one row per reminder, per recipient,
per channel, per day. That single row is what stops a second send on the same day and is
what a retry updates, so retrying is always safe.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.platform.access.public import role_holders
from app.platform.audit.public import record
from app.platform.notifications import events as ev
from app.platform.notifications import service
from app.platform.notifications.rules import CHANNELS

SENT = "sent"
PENDING_PROVIDER = "pending_provider"
FAILED = "failed"
MAX_ATTEMPTS = 3
LOG_LIMIT = 50

FIELDS = (
    "id, event_kind, event_key, recipient_kind, recipient_id, recipient_name, channel,"
    " status, notification_id, attempts, last_error, title, priority, project, reference,"
    " sent_on, requested_by, created_at, updated_at"
)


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
        principal: Principal,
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
        principal: Principal,
        event: ev.ReminderEvent,
        recipient: ev.Recipient,
        user_id: uuid.UUID | None,
    ) -> ChannelResult:
        if user_id is None:
            return ChannelResult(FAILED, error="no person of this company to send it to")
        try:
            new_id = service.create(
                db,
                org_id=principal.org_id,
                recipient_user_id=user_id,
                source_module="notifications",
                event_type=event.kind,
                title=event.title[:200],
                body=event.message[:2000],
                kind="action" if event.priority == "high" else "info",
                subject_type=event.kind,
                subject_id=(event.reference or event.key)[:64],
                dedupe_key=f"{event.key}:{dt.date.today().isoformat()}"[:200],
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
        principal: Principal,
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
    """The people of this company behind a recipient. A vendor has none here."""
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
    principal: Principal,
    event: ev.ReminderEvent,
    recipient: ev.Recipient,
    channel: str,
    result: ChannelResult,
    *,
    today: dt.date,
    existing_id: uuid.UUID | None = None,
    attempts: int = 1,
) -> None:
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
        return
    db.execute(
        text(
            "INSERT INTO notification_deliveries (id, org_id, event_kind, event_key,"
            " recipient_kind, recipient_id, recipient_name, channel, status, notification_id,"
            " attempts, last_error, title, priority, project, reference, sent_on, requested_by)"
            " VALUES (:id, :o, :kind, :key, :rk, :ri, :rn, :c, :s, :n, :a, :e, :t, :p, :proj,"
            " :ref, :d, :by)"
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
            "p": event.priority,
            "proj": (event.project or None) and event.project[:64],
            "ref": (event.reference or None) and event.reference[:64],
            "d": today,
            "by": principal.user_id,
        },
    )


def _deliver_one(
    db: Session,
    principal: Principal,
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
    _write(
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
    counts[result.status] += 1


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
    today = dt.date.today()
    counts = {SENT: 0, PENDING_PROVIDER: 0, FAILED: 0, "skipped": 0, "exhausted": 0}
    asked = set(keys or [])
    chosen = [
        (event, channels)
        for event, channels in ev.collect(db, principal, kinds=kinds)
        if not asked or event.key in asked
    ]
    for event, channels in chosen:
        for recipient in event.recipients:
            for channel in channels:
                _deliver_one(db, principal, event, recipient, channel, today, counts)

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


def log(db: Session, principal: Principal, *, limit: int = LOG_LIMIT) -> list[dict[str, Any]]:
    """The company's delivery log, newest first."""
    rows = (
        db.execute(
            text(
                f"SELECT {FIELDS} FROM notification_deliveries"  # noqa: S608 - fixed columns
                " WHERE org_id = app_current_org()"
                " ORDER BY created_at DESC, id DESC LIMIT :limit"
            ),
            {"limit": max(1, min(limit, 200))},
        )
        .mappings()
        .all()
    )
    return [
        {
            "id": str(r["id"]),
            "event_kind": r["event_kind"],
            "event_key": r["event_key"],
            "recipient": {
                "kind": r["recipient_kind"],
                "id": r["recipient_id"],
                "name": r["recipient_name"],
            },
            "channel": r["channel"],
            "status": r["status"],
            "delivered": r["status"] == SENT,
            "notification_id": str(r["notification_id"]) if r["notification_id"] else None,
            "attempts": r["attempts"],
            "last_error": r["last_error"],
            "title": r["title"],
            "priority": r["priority"],
            "project": r["project"],
            "reference": r["reference"],
            "sent_on": r["sent_on"],
            "requested_by": str(r["requested_by"]) if r["requested_by"] else None,
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }
        for r in rows
    ]
