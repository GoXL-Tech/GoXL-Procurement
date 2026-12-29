"""Sent Log and dashboard counters (Notification Center, Phase 4).

Phase 3 already sends reminders and writes one row per delivery. Phase 4 adds what the
screen needs to read that history: the message text, filters, pages, and the four counters
at the top. The important rule tested here: a reminder is counted as sent only when it
really went out.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.principal import OrgKind
from app.platform.notifications import events, rules
from app.platform.notifications import public as notif
from app.platform.notifications.clock import business_day
from tests.access_harness import Acx, Buyer

API = "/api/v1"
LOG = f"{API}/notifications/deliveries"
DASH = f"{API}/notifications/dashboard"
SEND = f"{API}/notifications/events/send"
SOURCE = "phase4_source"


@dataclass
class FakeSource:
    """Stands in for a module that is not built yet (bills, RFQs, stock, ...)."""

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


@pytest.fixture(scope="module")
def buyer(acx: Acx) -> Buyer:
    return acx.buyer()


def event(kind: str, *, to: Sequence[events.Recipient], **extra: Any) -> events.ReminderEvent:
    fields: dict[str, Any] = {
        "kind": kind,
        "key": f"{kind}:REF-1",
        "title": f"{rules.EVENTS[kind]} - REF-1",
        "message": "Bill BILL-77 of Steel Co (Rs 2,00,000) is 12 days overdue.",
        "recipients": tuple(to),
        "priority": "medium",
        "due_date": dt.date(2026, 12, 15),
        "project": "PRJ-A",
        "reference": "REF-1",
        "channels": ("inapp",),
    }
    fields.update(extra)
    return events.ReminderEvent(**fields)


def page(acx: Acx, headers: dict[str, str], **params: Any) -> dict[str, Any]:
    r = acx.client.get(LOG, headers=headers, params=params)
    assert r.status_code == 200, r.text
    return dict(r.json())


def rows(acx: Acx, headers: dict[str, str], **params: Any) -> list[dict[str, Any]]:
    return list(page(acx, headers, **params)["items"])


def dash(acx: Acx, headers: dict[str, str]) -> dict[str, Any]:
    r = acx.client.get(DASH, headers=headers)
    assert r.status_code == 200, r.text
    return dict(r.json())


def send(acx: Acx, headers: dict[str, str], body: dict[str, Any] | None = None) -> Any:
    return acx.client.post(SEND, json=body or {}, headers=headers)


# -- Part A: the Sent Log ----------------------------------------------------------------


def test_an_empty_log_reads_as_empty(acx: Acx) -> None:
    b = acx.buyer()
    body = page(acx, b.admin)
    assert body["items"] == [] and body["next"] is None
    assert body["counters"]["sent_today"] == 0 and body["counters"]["total_sent"] == 0


def test_a_sent_reminder_shows_everything_the_screen_needs(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    person_id, _ = acx.member(b)
    source.add(event("bill_overdue", to=[events.Recipient("user", str(person_id), "Asha")]))
    assert send(acx, b.admin).json()["sent"] == 1

    row = rows(acx, b.admin)[0]
    assert row["sent_at"] is not None  # date and time
    assert row["event_kind"] == "bill_overdue"
    assert row["event_label"] == "Overdue bill payment"  # the words the screen shows
    assert row["title"] == "Overdue bill payment - REF-1"
    assert "BILL-77" in row["message"]  # the message itself, new in Phase 4
    assert row["recipient"] == {"kind": "user", "id": str(person_id), "name": "Asha"}
    assert row["channel"] == "inapp"
    assert row["status"] == "sent" and row["delivered"] is True
    assert row["failure_reason"] is None and row["waiting_reason"] is None
    assert row["notification_id"] is not None
    assert row["priority"] == "medium" and row["project"] == "PRJ-A"
    assert row["reference"] == "REF-1"
    assert row["requested_by"] == str(b.admin_id)


def test_the_three_outcomes_are_told_apart(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    person_id, _ = acx.member(b)
    stranger = uuid.uuid4()  # not of this company: the in-app send fails
    source.add(
        event("bill_due", to=[events.Recipient("user", str(person_id))], key="ok"),
        event(
            "gst_risk",
            to=[events.Recipient("user", str(person_id))],
            key="waiting",
            channels=("email",),
        ),
        event("low_stock", to=[events.Recipient("user", str(stranger))], key="broken"),
    )
    result = send(acx, b.admin).json()
    assert (result["sent"], result["pending_provider"], result["failed"]) == (1, 1, 1)

    by_status = {r["status"]: r for r in rows(acx, b.admin)}
    assert by_status["sent"]["delivered"] is True
    assert by_status["sent"]["failure_reason"] is None

    waiting = by_status["pending_provider"]
    assert waiting["delivered"] is False
    assert "provider" in waiting["waiting_reason"]
    assert waiting["failure_reason"] is None

    failed = by_status["failed"]
    assert failed["delivered"] is False
    assert "not a user of this company" in failed["failure_reason"]


def test_filters(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    person_id, _ = acx.member(b)
    to = [events.Recipient("user", str(person_id))]
    source.add(
        event("bill_due", to=to, key="a", reference="BILL-1"),
        event("low_stock", to=to, key="b", reference="ITEM-9", channels=("email",)),
    )
    send(acx, b.admin)

    assert len(rows(acx, b.admin)) == 2
    assert [r["event_kind"] for r in rows(acx, b.admin, status="sent")] == ["bill_due"]
    assert [r["channel"] for r in rows(acx, b.admin, status="pending_provider")] == ["email"]
    assert [r["event_kind"] for r in rows(acx, b.admin, kind="low_stock")] == ["low_stock"]
    assert len(rows(acx, b.admin, kind=["bill_due", "low_stock"])) == 2
    assert [r["channel"] for r in rows(acx, b.admin, channel="inapp")] == ["inapp"]
    assert len(rows(acx, b.admin, recipient_kind="user")) == 2
    assert len(rows(acx, b.admin, recipient_kind="vendor")) == 0
    assert [r["reference"] for r in rows(acx, b.admin, reference="ITEM-9")] == ["ITEM-9"]

    today = business_day()  # the log filters by the day in India, not the server's day
    assert len(rows(acx, b.admin, date_from=today.isoformat())) == 2
    assert len(rows(acx, b.admin, date_to=today.isoformat())) == 2
    tomorrow = (today + dt.timedelta(days=1)).isoformat()
    assert rows(acx, b.admin, date_from=tomorrow) == []


def test_bad_filter_values_are_refused(acx: Acx, buyer: Buyer) -> None:
    assert acx.client.get(f"{LOG}?status=posted", headers=buyer.admin).status_code == 422
    assert acx.client.get(f"{LOG}?channel=pigeon", headers=buyer.admin).status_code == 422
    assert acx.client.get(f"{LOG}?recipient_kind=robot", headers=buyer.admin).status_code == 422
    assert acx.client.get(f"{LOG}?kind=made_up", headers=buyer.admin).status_code == 422
    assert acx.client.get(f"{LOG}?limit=500", headers=buyer.admin).status_code == 422
    r = acx.client.get(f"{LOG}?date_from=2026-12-02&date_to=2026-12-01", headers=buyer.admin)
    assert r.status_code == 422 and "after" in r.text


def test_paging_through_the_log(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    person_id, _ = acx.member(b)
    to = [events.Recipient("user", str(person_id))]
    source.add(*(event("delivery", to=to, key=f"k{n}") for n in range(5)))
    assert send(acx, b.admin).json()["sent"] == 5

    first = page(acx, b.admin, limit=2)
    assert len(first["items"]) == 2 and first["next"] is not None
    second = page(acx, b.admin, limit=2, **first["next"])
    assert len(second["items"]) == 2
    third = page(acx, b.admin, limit=2, **second["next"])
    assert len(third["items"]) == 1 and third["next"] is None

    seen = [r["id"] for r in first["items"] + second["items"] + third["items"]]
    assert len(set(seen)) == 5  # every row once, none twice


def test_newest_first(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    person_id, _ = acx.member(b)
    to = [events.Recipient("user", str(person_id))]
    source.add(event("approval", to=to, key="first"))
    send(acx, b.admin)
    source.add(event("po_ack", to=to, key="second"))
    send(acx, b.admin)
    assert [r["event_kind"] for r in rows(acx, b.admin)] == ["po_ack", "approval"]


# -- Part B: the dashboard ---------------------------------------------------------------


def test_an_untouched_company_sees_zeros_and_automatic_mode_not_running(acx: Acx) -> None:
    b = acx.buyer()
    body = dash(acx, b.admin)
    assert body["events_needing_reminders"] == 0 and body["high_priority"] == 0
    assert body["sent_today"] == 0 and body["total_sent"] == 0
    # The company's rules say automatic reminders are on by default...
    assert body["automatic_mode"]["configured"] is True
    # ...but its own reminders are not sent by themselves, and the answer says so.
    assert body["automatic_mode"]["running"] is False
    assert "a person has to press send" in body["automatic_mode"]["note"]
    # "approval" reminders come from the approval engine; bill and GST ones
    # from payables; low stock from inventory; certificate expiry from vendors.
    assert sorted(body["event_types_without_a_source"]) == sorted(
        set(rules.EVENTS)
        - {"approval", "bill_due", "bill_overdue", "gst_risk", "low_stock", "vendor_doc_expiry"}
    )


def test_counters_follow_what_was_really_sent(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    person_id, _ = acx.member(b)
    stranger = uuid.uuid4()
    to = [events.Recipient("user", str(person_id))]
    source.add(
        event("bill_due", to=to, key="ok1"),
        event("delivery", to=to, key="ok2"),
        event("gst_risk", to=to, key="waiting", channels=("sms",)),
        event("low_stock", to=[events.Recipient("user", str(stranger))], key="broken"),
    )
    send(acx, b.admin)

    body = dash(acx, b.admin)
    assert body["sent_today"] == 2
    assert body["total_sent"] == 2
    # The waiting and failed ones are reported, but never as sent.
    assert body["not_delivered"]["pending_provider_today"] == 1
    assert body["not_delivered"]["failed_today"] == 1
    assert body["not_delivered"]["pending_provider_total"] == 1
    assert body["not_delivered"]["failed_total"] == 1


def test_events_needing_reminders_and_high_priority(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    to = [events.Recipient("role", "accounts_finance")]
    source.add(
        event("bill_overdue", to=to, key="a", priority="high"),
        event("invoice_issue", to=to, key="b", priority="high"),
        event("bulk_expiry", to=to, key="c", priority="low"),
    )
    body = dash(acx, b.admin)
    assert body["events_needing_reminders"] == 3
    assert body["high_priority"] == 2
    assert body["by_priority"] == {"high": 2, "medium": 0, "low": 1}


def test_an_event_type_switched_off_leaves_the_counter(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    source.add(event("gst_risk", to=[events.Recipient("role", "accounts_finance")]))
    assert dash(acx, b.admin)["events_needing_reminders"] == 1
    acx.client.put(
        f"{API}/notifications/rules", json={"events": {"gst_risk": False}}, headers=b.admin
    )
    assert dash(acx, b.admin)["events_needing_reminders"] == 0


def test_automatic_mode_follows_the_saved_rule_but_still_does_not_run(acx: Acx) -> None:
    b = acx.buyer()
    acx.client.put(f"{API}/notifications/rules", json={"auto_scan": False}, headers=b.admin)
    body = dash(acx, b.admin)
    assert body["automatic_mode"]["configured"] is False
    assert body["automatic_mode"]["running"] is False


def test_the_dashboard_says_which_channels_really_deliver(acx: Acx, buyer: Buyer) -> None:
    delivers = {c["id"]: c["delivers"] for c in dash(acx, buyer.admin)["channels"]}
    assert delivers == {"inapp": True, "email": False, "sms": False, "whatsapp": False}


def test_the_log_page_carries_the_same_counters(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    person_id, _ = acx.member(b)
    source.add(event("rfq_deadline", to=[events.Recipient("user", str(person_id))]))
    send(acx, b.admin)
    assert page(acx, b.admin)["counters"]["total_sent"] == dash(acx, b.admin)["total_sent"]


# -- permissions and isolation -----------------------------------------------------------


def test_everybody_in_the_company_may_read_the_log_and_the_dashboard(
    acx: Acx, buyer: Buyer
) -> None:
    member_id, member = acx.member(buyer)
    assert "notifications.send" not in acx.perms(buyer, member_id)
    assert acx.client.get(LOG, headers=member).status_code == 200
    assert acx.client.get(DASH, headers=member).status_code == 200


def test_signing_in_is_required(acx: Acx) -> None:
    with TestClient(acx.client.app) as anonymous:
        assert anonymous.get(LOG).status_code == 401
        assert anonymous.get(DASH).status_code == 401


def test_a_vendor_user_sees_neither(acx: Acx) -> None:
    org = acx.world.org(OrgKind.VENDOR)
    _, email = acx.user(org.id, kind=OrgKind.VENDOR)
    headers = acx.login(email)
    assert acx.client.get(LOG, headers=headers).status_code == 403
    assert acx.client.get(DASH, headers=headers).status_code == 403


def test_one_company_never_sees_another_companys_history_or_counters(
    acx: Acx, source: FakeSource
) -> None:
    a, b = acx.buyer(), acx.buyer()
    person_a, _ = acx.member(a)
    source.add(event("bill_overdue", to=[events.Recipient("user", str(person_a))]))
    assert send(acx, a.admin).json()["sent"] == 1

    assert len(rows(acx, a.admin)) == 1
    assert dash(acx, a.admin)["total_sent"] == 1

    assert rows(acx, b.admin) == []
    assert dash(acx, b.admin)["total_sent"] == 0
    assert dash(acx, b.admin)["sent_today"] == 0


def test_a_filter_cannot_reach_another_companys_rows(acx: Acx, source: FakeSource) -> None:
    a, b = acx.buyer(), acx.buyer()
    person_a, _ = acx.member(a)
    source.add(
        event("delivery", to=[events.Recipient("user", str(person_a))], reference="SECRET-1")
    )
    send(acx, a.admin)
    assert rows(acx, b.admin, reference="SECRET-1") == []
    assert rows(acx, b.admin, status="sent") == []
