"""Delivering outbox events to the modules that consume them.

Modules publish with `app.core.events.publish`, which writes the event in the same
transaction as the change that caused it. This relay is the other half: it reads events
that have not been delivered and hands each one to every registered consumer, inside that
organisation's tenant context and only while the consumer's capability is available.

Three transactions per (event, consumer), for a reason:

1. **claim** — insert or bump `relay_deliveries`, and commit. The attempt is counted even
   if the handler later crashes, so a handler that always fails cannot retry forever.
2. **handle** — the capability check, the handler, and `status = 'done'` in one
   transaction, so a handler's own writes and the record that it ran commit together. A
   crash anywhere rolls back both and the event is tried again: handlers need not be
   idempotent for a *partial* run, only for a repeated one.
3. **failure** — only when the handler raised: records the error and, past `max_attempts`,
   gives up with `status = 'failed'` and an audit entry.

An event is marked published once no consumer is still pending. An event nobody consumes
is published at once, so the backlog drains rather than growing for ever.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import tenant_session
from app.core.principal import OrgKind
from app.platform.audit.public import record
from app.platform.entitlements.public import is_available
from app.platform.organisations.public import get_kind

DEFAULT_BATCH = 100
DEFAULT_MAX_ATTEMPTS = 5


@dataclass(frozen=True)
class Event:
    """One published fact. `payload` is the publisher's; treat it as data, not as a
    command, and never trust it to name the organisation — `org_id` does that."""

    id: int
    org_id: uuid.UUID
    module: str
    event_type: str
    version: int
    payload: dict[str, Any]
    occurred_at: datetime


EventHandler = Callable[[Session, Event], None]


@dataclass(frozen=True)
class Subscription:
    consumer: str
    capability: str | None
    handler: EventHandler


_SUBSCRIPTIONS: dict[tuple[str, int], list[Subscription]] = {}


def subscribe(
    event_type: str, version: int, *, consumer: str, capability: str | None, handler: EventHandler
) -> None:
    subs = _SUBSCRIPTIONS.setdefault((event_type, version), [])
    if any(s.consumer == consumer for s in subs):
        raise ValueError(f"{consumer!r} already consumes {event_type} v{version}")
    subs.append(Subscription(consumer, capability, handler))


def unsubscribe(event_type: str, version: int, consumer: str) -> None:
    key = (event_type, version)
    subs = [s for s in _SUBSCRIPTIONS.get(key, []) if s.consumer != consumer]
    if subs:
        _SUBSCRIPTIONS[key] = subs
    else:
        _SUBSCRIPTIONS.pop(key, None)


def subscribers(event_type: str, version: int) -> list[Subscription]:
    return list(_SUBSCRIPTIONS.get((event_type, version), []))


@dataclass
class RelayReport:
    """What one pass did. `failed` counts handlers that raised and will be tried again;
    `dead_lettered` counts those that ran out of attempts."""

    read: int = 0
    delivered: int = 0
    skipped: int = 0
    failed: int = 0
    dead_lettered: int = 0
    published: int = 0
    errors: list[str] = field(default_factory=list)


def _pending(limit: int) -> list[Event]:
    with tenant_session(org_id=None, org_kind=None) as db:
        rows = db.execute(
            text(
                "SELECT id, org_id, module, event_type, event_version, payload, occurred_at"
                " FROM outbox_pending(:limit)"
            ),
            {"limit": limit},
        ).all()
    return [
        Event(
            id=r.id,
            org_id=r.org_id,
            module=r.module,
            event_type=r.event_type,
            version=r.event_version,
            payload=r.payload,
            occurred_at=r.occurred_at,
        )
        for r in rows
    ]


def _claim(event: Event, consumer: str) -> int | None:
    """Reserve this (event, consumer) and return the attempt number, or None if another
    pass already finished it. The primary key serialises two relays racing for the pair."""
    with tenant_session(org_id=event.org_id, org_kind=None) as db:
        attempts = db.scalar(
            text(
                "INSERT INTO relay_deliveries (outbox_id, consumer, org_id, status, attempts)"
                " VALUES (:id, :consumer, :org, 'pending', 1)"
                " ON CONFLICT (outbox_id, consumer) DO UPDATE"
                "   SET attempts = relay_deliveries.attempts + 1"
                " WHERE relay_deliveries.status = 'pending'"
                " RETURNING attempts"
            ),
            {"id": event.id, "consumer": consumer, "org": event.org_id},
        )
    return int(attempts) if attempts is not None else None


def _finish(event: Event, consumer: str, status: str) -> None:
    with tenant_session(org_id=event.org_id, org_kind=None) as db:
        db.execute(
            text(
                "UPDATE relay_deliveries SET status = :status, completed_at = now()"
                " WHERE outbox_id = :id AND consumer = :consumer"
            ),
            {"id": event.id, "consumer": consumer, "status": status},
        )


def _record_failure(
    event: Event, sub: Subscription, attempts: int, error: str, give_up: bool
) -> None:
    with tenant_session(org_id=event.org_id, org_kind=None) as db:
        db.execute(
            text(
                "UPDATE relay_deliveries"
                "   SET last_error = :error,"
                "       status = CASE WHEN :give_up THEN 'failed' ELSE 'pending' END,"
                "       completed_at = CASE WHEN :give_up THEN now() ELSE NULL END"
                " WHERE outbox_id = :id AND consumer = :consumer"
            ),
            {"id": event.id, "consumer": sub.consumer, "error": error[:2000], "give_up": give_up},
        )
        if give_up:
            record(
                db,
                org_id=event.org_id,
                action="relay.delivery_failed",
                subject_type="outbox_event",
                subject_id=str(event.id),
                data={
                    "consumer": sub.consumer,
                    "event_type": event.event_type,
                    "version": event.version,
                    "attempts": attempts,
                    "error": error[:500],
                },
            )


def _deliver(event: Event, sub: Subscription, report: RelayReport, max_attempts: int) -> None:
    attempts = _claim(event, sub.consumer)
    if attempts is None:
        return  # another pass already delivered, skipped or gave up on this pair
    try:
        with tenant_session(org_id=event.org_id, org_kind=None) as probe:
            kind = get_kind(probe, event.org_id)
        if kind is None:
            raise LookupError(f"organisation {event.org_id} no longer exists")
        with tenant_session(org_id=event.org_id, org_kind=OrgKind(kind)) as db:
            if sub.capability is not None and not is_available(db, event.org_id, sub.capability):
                db.execute(
                    text(
                        "UPDATE relay_deliveries SET status = 'skipped', completed_at = now()"
                        " WHERE outbox_id = :id AND consumer = :consumer"
                    ),
                    {"id": event.id, "consumer": sub.consumer},
                )
                report.skipped += 1
                return
            sub.handler(db, event)
            db.execute(
                text(
                    "UPDATE relay_deliveries SET status = 'done', completed_at = now()"
                    " WHERE outbox_id = :id AND consumer = :consumer"
                ),
                {"id": event.id, "consumer": sub.consumer},
            )
        report.delivered += 1
    except Exception as exc:  # a consumer must never stop the relay for everyone else
        give_up = attempts >= max_attempts
        message = f"{type(exc).__name__}: {exc}"
        _record_failure(event, sub, attempts, message, give_up)
        report.errors.append(f"{event.event_type}#{event.id} -> {sub.consumer}: {message}")
        if give_up:
            report.dead_lettered += 1
        else:
            report.failed += 1


def _publish_if_settled(event: Event) -> bool:
    """Mark the event delivered once no consumer is still pending."""
    with tenant_session(org_id=event.org_id, org_kind=None) as db:
        unfinished = db.scalar(
            text(
                "SELECT count(*) FROM relay_deliveries WHERE outbox_id = :id AND status = 'pending'"
            ),
            {"id": event.id},
        )
        if unfinished:
            return False
        return bool(db.scalar(text("SELECT outbox_mark_published(:id)"), {"id": event.id}))


def run_once(
    *, limit: int = DEFAULT_BATCH, max_attempts: int = DEFAULT_MAX_ATTEMPTS
) -> RelayReport:
    """Deliver one batch of undelivered events, oldest first. Safe to run concurrently."""
    report = RelayReport()
    for event in _pending(limit):
        report.read += 1
        for sub in subscribers(event.event_type, event.version):
            _deliver(event, sub, report, max_attempts)
        if _publish_if_settled(event):
            report.published += 1
    return report


def drain(*, limit: int = DEFAULT_BATCH, max_attempts: int = DEFAULT_MAX_ATTEMPTS) -> RelayReport:
    """Keep going until a pass publishes nothing more. For the CLI and for tests."""
    total = RelayReport()
    while True:
        report = run_once(limit=limit, max_attempts=max_attempts)
        total.read += report.read
        total.delivered += report.delivered
        total.skipped += report.skipped
        total.failed += report.failed
        total.dead_lettered += report.dead_lettered
        total.published += report.published
        total.errors.extend(report.errors)
        if report.published == 0:
            return total
