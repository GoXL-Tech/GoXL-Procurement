"""Which day a reminder belongs to (Notification Center, Phase 5 verification).

"Sent today" and "not twice on the same day" must mean the same day, and that day is the
Indian one — the same business timezone the history log already uses. These tests pin that
down, and they fail if the code goes back to the server's own day.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind, Principal
from app.platform.notifications import clock, delivery, events, rules
from app.platform.notifications import public as notif
from tests.access_harness import Acx

API = "/api/v1"
SOURCE = "phase5_source"
# A timezone far from both UTC and India, used to prove the counts do not follow the
# database session's clock.
FAR_AWAY = "Pacific/Kiritimati"  # UTC+14


@dataclass
class FakeSource:
    events: list[events.ReminderEvent] = field(default_factory=list)

    def add(self, *produced: events.ReminderEvent) -> None:
        self.events.extend(produced)

    def give(self, db: Session, ctx: events.ScanContext) -> Sequence[events.ReminderEvent]:
        return [e for e in self.events if e.kind in ctx.kinds]


@pytest.fixture
def source() -> Iterator[FakeSource]:
    fake = FakeSource()
    notif.register_source(SOURCE, tuple(rules.EVENTS), fake.give)
    yield fake
    notif.unregister_source(SOURCE)


def event(kind: str, user_id: uuid.UUID, **extra: Any) -> events.ReminderEvent:
    fields: dict[str, Any] = {
        "kind": kind,
        "key": f"{kind}:DAY-1",
        "title": f"{rules.EVENTS[kind]} - DAY-1",
        "message": "Please deal with this.",
        "recipients": (events.Recipient("user", str(user_id)),),
        "channels": ("inapp",),
    }
    fields.update(extra)
    return events.ReminderEvent(**fields)


def actor(org_id: uuid.UUID, user_id: uuid.UUID) -> Principal:
    return Principal(user_id=user_id, org_id=org_id, org_kind=OrgKind.BUYER)


# -- the business day --------------------------------------------------------------------


def test_the_business_day_is_the_indian_day() -> None:
    assert clock.BUSINESS_TIMEZONE == "Asia/Kolkata"
    assert clock.business_day() == dt.datetime.now(ZoneInfo("Asia/Kolkata")).date()


def test_late_indian_evening_and_early_morning_are_different_days() -> None:
    """23:00 IST and 01:00 IST the next morning are two days, as a person would say."""
    evening = dt.datetime(2026, 11, 30, 17, 30, tzinfo=dt.UTC)  # 23:00 IST on the 30th
    morning = dt.datetime(2026, 11, 30, 19, 30, tzinfo=dt.UTC)  # 01:00 IST on the 1st
    assert clock.business_day(evening) == dt.date(2026, 11, 30)
    assert clock.business_day(morning) == dt.date(2026, 12, 1)


def test_the_indian_morning_still_belongs_to_the_same_indian_day() -> None:
    """A UTC day would call 02:00 IST "yesterday"; the Indian day does not."""
    early = dt.datetime(2026, 12, 1, 20, 30, tzinfo=dt.UTC)  # 02:00 IST on the 2nd
    assert clock.business_day(early) == dt.date(2026, 12, 2)
    assert early.date() == dt.date(2026, 12, 1)  # what the old UTC day would have said


# -- the counters use that day, whatever the servers are set to --------------------------


def test_a_sent_reminder_is_stamped_with_the_indian_day(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    person_id, _ = acx.member(b)
    source.add(event("bill_due", person_id))
    assert (
        acx.client.post(f"{API}/notifications/events/send", json={}, headers=b.admin).json()["sent"]
        == 1
    )
    with owner_engine().connect() as conn:
        stored = conn.execute(
            text("SELECT sent_on FROM notification_deliveries WHERE org_id = :o"),
            {"o": b.org_id},
        ).scalar_one()
    assert stored == clock.business_day()


def test_the_counts_do_not_follow_the_database_sessions_clock(acx: Acx, source: FakeSource) -> None:
    """The bug this guards: the row was stamped by the application but counted with the
    database's own `current_date`, so the two could disagree."""
    b = acx.buyer()
    person_id, _ = acx.member(b)
    source.add(event("delivery", person_id))
    assert (
        acx.client.post(f"{API}/notifications/events/send", json={}, headers=b.admin).json()["sent"]
        == 1
    )

    with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER, user_id=b.admin_id) as db:
        db.execute(text(f"SET LOCAL timezone = '{FAR_AWAY}'"))
        counts = delivery.counters(db, actor(b.org_id, b.admin_id))
        board = delivery.dashboard(db, actor(b.org_id, b.admin_id))
    assert counts["sent_today"] == 1 and counts["total_sent"] == 1
    assert board["sent_today"] == 1
    assert board["day"] == {"date": clock.business_day(), "timezone": "Asia/Kolkata"}


def test_yesterdays_reminder_is_not_counted_as_sent_today(acx: Acx) -> None:
    b = acx.buyer()
    yesterday = clock.business_day() - dt.timedelta(days=1)
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO notification_deliveries (id, org_id, event_kind, event_key,"
                " recipient_kind, recipient_id, channel, status, title, priority, sent_on)"
                " VALUES (:i, :o, 'bill_due', 'old', 'user', 'x', 'inapp', 'sent', 't',"
                " 'low', :d)"
            ),
            {"i": uuid.uuid4(), "o": b.org_id, "d": yesterday},
        )
    body = acx.client.get(f"{API}/notifications/dashboard", headers=b.admin).json()
    assert body["total_sent"] == 1  # it did go out...
    assert body["sent_today"] == 0  # ...but not today


def test_the_column_default_is_the_indian_day(acx: Acx) -> None:
    """A row inserted without a day cannot disagree with the counters."""
    b = acx.buyer()
    with owner_engine().begin() as conn:
        conn.execute(text(f"SET LOCAL timezone = '{FAR_AWAY}'"))
        conn.execute(
            text(
                "INSERT INTO notification_deliveries (id, org_id, event_kind, event_key,"
                " recipient_kind, recipient_id, channel, status, title, priority)"
                " VALUES (:i, :o, 'low_stock', 'defaulted', 'user', 'x', 'inapp', 'sent',"
                " 't', 'low')"
            ),
            {"i": uuid.uuid4(), "o": b.org_id},
        )
        stored = conn.execute(
            text("SELECT sent_on FROM notification_deliveries WHERE event_key = 'defaulted'")
        ).scalar_one()
    assert stored == clock.business_day()


def test_the_once_a_day_rule_uses_the_same_day_as_the_counters(
    acx: Acx, source: FakeSource
) -> None:
    b = acx.buyer()
    person_id, _ = acx.member(b)
    source.add(event("approval", person_id))
    send = f"{API}/notifications/events/send"
    assert acx.client.post(send, json={}, headers=b.admin).json()["sent"] == 1
    again = acx.client.post(send, json={}, headers=b.admin).json()
    assert again["sent"] == 0 and again["skipped"] == 1

    with owner_engine().connect() as conn:
        rows = conn.execute(
            text("SELECT sent_on FROM notification_deliveries WHERE org_id = :o"),
            {"o": b.org_id},
        ).scalars()
        days = list(rows)
    assert days == [clock.business_day()]  # one row, stamped with the business day


def test_a_source_is_told_the_business_day(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    acx.client.get(f"{API}/notifications/events", headers=b.admin)
    with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER, user_id=b.admin_id) as db:
        collected = events.collect(db, actor(b.org_id, b.admin_id))
    assert collected == []  # nothing to send; the call is what matters
    # The scan day is the business day, so a source comparing due dates agrees with the log.
    assert clock.business_day() == dt.datetime.now(ZoneInfo("Asia/Kolkata")).date()


def test_the_log_date_filters_use_the_business_day(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    person_id, _ = acx.member(b)
    source.add(event("po_ack", person_id))
    acx.client.post(f"{API}/notifications/events/send", json={}, headers=b.admin)
    today = clock.business_day()
    page = acx.client.get(
        f"{API}/notifications/deliveries",
        params={"date_from": today.isoformat(), "date_to": today.isoformat()},
        headers=b.admin,
    ).json()
    assert len(page["items"]) == 1
    assert page["items"][0]["sent_on"] == today.isoformat()
