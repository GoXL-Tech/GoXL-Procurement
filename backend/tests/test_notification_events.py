"""Upcoming events and reminder delivery (Notification Center, Phase 3).

No bills, RFQs, purchase orders or stock modules exist yet, so these tests register a test
event source — exactly the interface a real module will use — and then check the whole
pipeline: the company's rules are applied, the events are shaped and sorted, in-app
reminders really arrive, e-mail / SMS / WhatsApp are never claimed as delivered, the same
reminder never goes twice in a day, failures are recorded and retried, only an authorised
person may send, and nothing crosses a company boundary.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.db import tenant_session
from app.core.principal import OrgKind, Principal
from app.platform.notifications import delivery, events, rules
from app.platform.notifications import public as notif
from app.platform.notifications.clock import business_day
from tests.access_harness import Acx, Buyer

API = "/api/v1"
EVENTS = f"{API}/notifications/events"
SEND = f"{EVENTS}/send"
LOG = f"{API}/notifications/deliveries"
ALL_KINDS = tuple(rules.EVENTS)
SOURCE = "test_source"


def event(kind: str, *, to: Sequence[events.Recipient], **extra: Any) -> events.ReminderEvent:
    fields: dict[str, Any] = {
        "kind": kind,
        "key": f"{kind}:REF-1",
        "title": f"{rules.EVENTS[kind]} - REF-1",
        "message": f"Please deal with the {rules.EVENTS[kind].lower()} on REF-1.",
        "recipients": tuple(to),
        "priority": "medium",
        "due_date": dt.date(2026, 12, 15),
        "project": "PRJ-A",
        "reference": "REF-1",
        "channels": ("inapp", "email"),
    }
    fields.update(extra)
    return events.ReminderEvent(**fields)


@dataclass
class FakeSource:
    """Stands in for a module that is not built yet (bills, RFQs, stock, ...)."""

    events: list[events.ReminderEvent] = field(default_factory=list)
    contexts: list[events.ScanContext] = field(default_factory=list)

    def add(self, *produced: events.ReminderEvent) -> None:
        self.events.extend(produced)

    def give(self, db: Session, ctx: events.ScanContext) -> Sequence[events.ReminderEvent]:
        self.contexts.append(ctx)
        return [e for e in self.events if e.kind in ctx.kinds]


@pytest.fixture
def source() -> Iterator[FakeSource]:
    fake = FakeSource()
    notif.register_source(SOURCE, ALL_KINDS, fake.give)
    yield fake
    notif.unregister_source(SOURCE)


@pytest.fixture(scope="module")
def buyer(acx: Acx) -> Buyer:
    return acx.buyer()


def upcoming(acx: Acx, headers: dict[str, str], **params: Any) -> list[dict[str, Any]]:
    r = acx.client.get(EVENTS, headers=headers, params=params)
    assert r.status_code == 200, r.text
    return list(r.json())


def send(acx: Acx, headers: dict[str, str], body: dict[str, Any] | None = None) -> Any:
    return acx.client.post(SEND, json=body or {}, headers=headers)


def log(acx: Acx, headers: dict[str, str]) -> list[dict[str, Any]]:
    """The Sent Log rows (Phase 4 wraps them in a page with `next` and `counters`)."""
    r = acx.client.get(LOG, headers=headers)
    assert r.status_code == 200, r.text
    return list(r.json()["items"])


def inbox(acx: Acx, headers: dict[str, str]) -> list[str]:
    r = acx.client.get(f"{API}/notifications", headers=headers)
    assert r.status_code == 200, r.text
    return [i["title"] for i in r.json()["items"]]


# -- Part A: upcoming events -------------------------------------------------------------


def test_no_source_means_nothing_to_remind(acx: Acx, buyer: Buyer) -> None:
    assert upcoming(acx, buyer.admin) == []
    body = acx.client.get(f"{EVENTS}/summary", headers=buyer.admin).json()
    assert body["total"] == 0
    # "approval" reminders come from the approval engine; bill and GST ones from payables;
    # low stock from inventory; vendor certificate expiry from vendors.
    assert sorted(body["event_types_without_a_source"]) == sorted(
        set(ALL_KINDS)
        - {"approval", "bill_due", "bill_overdue", "gst_risk", "low_stock", "vendor_doc_expiry"}
    )


def test_every_event_type_is_listed_with_its_details(
    acx: Acx, buyer: Buyer, source: FakeSource
) -> None:
    person = events.Recipient("user", str(buyer.admin_id), "Super Admin")
    source.add(*(event(kind, to=[person]) for kind in ALL_KINDS))

    listed = upcoming(acx, buyer.admin)
    assert len(listed) == len(ALL_KINDS)
    assert {e["kind"] for e in listed} == set(ALL_KINDS)
    one = next(e for e in listed if e["kind"] == "bill_overdue")
    assert one["label"] == "Overdue bill payment"
    assert one["title"].startswith("Overdue bill payment")
    assert one["message"]
    assert one["recipients"] == [{"kind": "user", "id": str(buyer.admin_id), "name": "Super Admin"}]
    assert one["priority"] == "medium"
    assert one["due_date"] == "2026-12-15"
    assert one["project"] == "PRJ-A" and one["reference"] == "REF-1"
    assert one["channels"] == ["inapp", "email"]  # both switched on by default


def test_summary_counts_by_type_and_priority(acx: Acx, buyer: Buyer, source: FakeSource) -> None:
    person = events.Recipient("role", "accounts_finance")
    source.add(event("bill_overdue", to=[person], priority="high"))
    source.add(event("low_stock", to=[person], key="low_stock:S-2"))
    body = acx.client.get(f"{EVENTS}/summary", headers=buyer.admin).json()
    assert body["total"] == 2
    assert body["by_kind"] == {"bill_overdue": 1, "low_stock": 1}
    assert body["by_priority"] == {"high": 1, "medium": 1, "low": 0}


def test_high_priority_and_earliest_due_date_come_first(
    acx: Acx, buyer: Buyer, source: FakeSource
) -> None:
    person = events.Recipient("role", "accounts_finance")
    source.add(event("low_stock", to=[person], key="a", priority="low"))
    source.add(
        event("delivery", to=[person], key="b", priority="high", due_date=dt.date(2026, 12, 20))
    )
    source.add(
        event("approval", to=[person], key="c", priority="high", due_date=dt.date(2026, 12, 1))
    )
    assert [e["key"] for e in upcoming(acx, buyer.admin)] == ["c", "b", "a"]


def test_an_event_type_switched_off_in_the_rules_is_not_listed(
    acx: Acx, source: FakeSource
) -> None:
    b = acx.buyer()
    source.add(event("gst_risk", to=[events.Recipient("role", "accounts_finance")]))
    assert len(upcoming(acx, b.admin)) == 1
    assert (
        acx.client.put(
            f"{API}/notifications/rules", json={"events": {"gst_risk": False}}, headers=b.admin
        ).status_code
        == 200
    )
    assert upcoming(acx, b.admin) == []


def test_channels_follow_the_companys_rules(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    source.add(
        event(
            "rfq_deadline",
            to=[events.Recipient("role", "accounts_finance")],
            channels=("inapp", "email", "sms"),
        )
    )
    acx.client.put(
        f"{API}/notifications/rules",
        json={"channels": {"email": False, "sms": False}},
        headers=b.admin,
    )
    assert upcoming(acx, b.admin)[0]["channels"] == ["inapp"]


def test_a_source_is_told_the_companys_lead_times(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    acx.client.put(f"{API}/notifications/rules", json={"lead_days": {"bill": 14}}, headers=b.admin)
    upcoming(acx, b.admin)
    context = source.contexts[-1]
    assert context.lead_days["bill"] == 14
    assert context.org_id == b.org_id
    # "Today" is the business day in India, whatever the server's own clock says.
    assert context.today == business_day()


def test_a_source_cannot_smuggle_in_a_switched_off_event(acx: Acx, source: FakeSource) -> None:
    """Even if a module answers for an event the company switched off, it is dropped."""
    b = acx.buyer()

    def rude(db: Session, ctx: events.ScanContext) -> Sequence[events.ReminderEvent]:
        return [event("low_stock", to=[events.Recipient("role", "accounts_finance")])]

    notif.register_source("rude_source", ("low_stock",), rude)
    try:
        acx.client.put(
            f"{API}/notifications/rules", json={"events": {"low_stock": False}}, headers=b.admin
        )
        assert upcoming(acx, b.admin) == []
    finally:
        notif.unregister_source("rude_source")


def test_a_source_cannot_invent_an_event_type_or_priority(acx: Acx) -> None:
    with pytest.raises(ValueError, match="unknown reminder event"):
        events.ReminderEvent(kind="made_up", key="k", title="t", message="m", recipients=())
    with pytest.raises(ValueError, match="priority must be"):
        event("low_stock", to=[], priority="urgent")
    with pytest.raises(ValueError, match="unknown channel"):
        event("low_stock", to=[], channels=("pigeon",))
    with pytest.raises(ValueError, match="recipient kind"):
        events.Recipient("robot", "x")
    with pytest.raises(ValueError, match="unknown reminder event"):
        notif.register_source("bad", ("not_a_kind",), lambda db, ctx: [])


def test_reading_events_needs_no_send_permission(
    acx: Acx, buyer: Buyer, source: FakeSource
) -> None:
    _, member = acx.member(buyer)
    source.add(event("approval", to=[events.Recipient("role", "accounts_finance")]))
    assert len(upcoming(acx, member)) == 1


def test_signing_in_is_required(acx: Acx) -> None:
    from fastapi.testclient import TestClient

    with TestClient(acx.client.app) as anonymous:
        assert anonymous.get(EVENTS).status_code == 401
        assert anonymous.post(SEND, json={}).status_code == 401
        assert anonymous.get(LOG).status_code == 401


def test_a_vendor_user_has_no_events_screen(acx: Acx) -> None:
    org = acx.world.org(OrgKind.VENDOR)
    _, email = acx.user(org.id, kind=OrgKind.VENDOR)
    headers = acx.login(email)
    assert acx.client.get(EVENTS, headers=headers).status_code == 403
    assert acx.client.post(SEND, json={}, headers=headers).status_code == 403
    assert acx.client.get(LOG, headers=headers).status_code == 403


# -- Part B: sending ---------------------------------------------------------------------


def test_sending_puts_the_reminder_in_the_persons_inbox(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    person_id, person = acx.member(b)
    source.add(event("delivery", to=[events.Recipient("user", str(person_id), "Site engineer")]))

    r = send(acx, b.admin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["events"] == 1 and body["sent"] == 1
    assert body["pending_provider"] == 1  # the e-mail copy was not sent
    assert "nothing" in body["note"]

    assert inbox(acx, person) == ["Delivery due - REF-1"]
    entries = log(acx, b.admin)
    inapp = next(e for e in entries if e["channel"] == "inapp")
    assert inapp["status"] == "sent" and inapp["delivered"] is True
    assert inapp["notification_id"] is not None
    assert inapp["recipient"] == {"kind": "user", "id": str(person_id), "name": "Site engineer"}
    assert inapp["event_kind"] == "delivery" and inapp["reference"] == "REF-1"


def test_email_sms_and_whatsapp_are_never_claimed_as_delivered(
    acx: Acx, source: FakeSource
) -> None:
    b = acx.buyer()
    person_id, _ = acx.member(b)
    acx.client.put(
        f"{API}/notifications/rules", json={"channels": {"whatsapp": True}}, headers=b.admin
    )
    source.add(
        event(
            "gst_risk",
            to=[events.Recipient("user", str(person_id))],
            channels=("email", "sms", "whatsapp"),
        )
    )
    body = send(acx, b.admin).json()
    assert body["sent"] == 0 and body["pending_provider"] == 3

    for entry in log(acx, b.admin):
        assert entry["channel"] in ("email", "sms", "whatsapp")
        assert entry["status"] == "pending_provider"
        assert entry["delivered"] is False
        assert entry["notification_id"] is None
        assert "no provider" in (entry["last_error"] or "") or "provider" in (
            entry["last_error"] or ""
        )

    channels = acx.client.get(f"{API}/notifications/channels", headers=b.admin).json()
    assert {c["id"]: c["delivers"] for c in channels} == {
        "inapp": True,
        "email": False,
        "sms": False,
        "whatsapp": False,
    }


def test_a_role_reminder_reaches_everybody_holding_the_role(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    _, first = acx.member(b, "accounts_finance")
    _, second = acx.member(b, "accounts_finance")
    _, outsider = acx.member(b)
    source.add(
        event(
            "bill_overdue",
            to=[events.Recipient("role", "accounts_finance", "Accounts")],
            channels=("inapp",),
        )
    )
    assert send(acx, b.admin).json()["sent"] == 1
    assert inbox(acx, first) == ["Overdue bill payment - REF-1"]
    assert inbox(acx, second) == ["Overdue bill payment - REF-1"]
    assert inbox(acx, outsider) == []


def test_a_vendor_reminder_cannot_be_delivered_yet(acx: Acx, source: FakeSource) -> None:
    """A vendor has no inbox inside the buyer's company; it is recorded, not claimed."""
    b = acx.buyer()
    source.add(
        event(
            "po_ack",
            to=[events.Recipient("vendor", str(uuid.uuid4()), "Steel Co")],
            channels=("inapp",),
        )
    )
    body = send(acx, b.admin).json()
    assert body["sent"] == 0 and body["failed"] == 1
    entry = log(acx, b.admin)[0]
    assert entry["status"] == "failed" and entry["delivered"] is False
    assert "no person of this company" in entry["last_error"]


def test_the_same_reminder_is_not_sent_twice_in_one_day(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    person_id, person = acx.member(b)
    source.add(
        event("approval", to=[events.Recipient("user", str(person_id))], channels=("inapp",))
    )
    assert send(acx, b.admin).json()["sent"] == 1
    again = send(acx, b.admin).json()
    assert again["sent"] == 0 and again["skipped"] == 1
    assert inbox(acx, person) == ["Approval pending - REF-1"]  # still only one
    assert len(log(acx, b.admin)) == 1  # and only one log row


def test_only_the_chosen_reminders_are_sent(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    person_id, person = acx.member(b)
    to = [events.Recipient("user", str(person_id))]
    source.add(event("bill_due", to=to, key="wanted", channels=("inapp",)))
    source.add(event("low_stock", to=to, key="not-wanted", channels=("inapp",)))

    body = send(acx, b.admin, {"keys": ["wanted"]}).json()
    assert body["events"] == 1 and body["sent"] == 1
    assert inbox(acx, person) == ["Bill due soon - REF-1"]

    by_kind = send(acx, b.admin, {"kinds": ["low_stock"]}).json()
    assert by_kind["sent"] == 1
    assert sorted(inbox(acx, person)) == ["Bill due soon - REF-1", "Low stock - REF-1"]


def test_a_failure_is_recorded_and_retried_up_to_three_times(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    stranger = uuid.uuid4()  # not a user of this company: the in-app send must fail
    source.add(
        event("invoice_issue", to=[events.Recipient("user", str(stranger))], channels=("inapp",))
    )

    first = send(acx, b.admin).json()
    assert first["failed"] == 1 and first["sent"] == 0
    entry = log(acx, b.admin)[0]
    assert entry["status"] == "failed" and entry["attempts"] == 1
    assert "not a user of this company" in entry["last_error"]

    # Asking again retries the same row rather than adding another.
    assert send(acx, b.admin).json()["failed"] == 1
    assert log(acx, b.admin)[0]["attempts"] == 2
    assert send(acx, b.admin).json()["failed"] == 1
    assert log(acx, b.admin)[0]["attempts"] == 3
    assert len(log(acx, b.admin)) == 1

    # After three attempts it stops trying and waits for a person.
    stopped = send(acx, b.admin).json()
    assert stopped["attempts_exhausted"] == 1 and stopped["failed"] == 0
    assert log(acx, b.admin)[0]["attempts"] == 3


def test_a_send_is_recorded_in_the_history_log(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    person_id, _ = acx.member(b)
    source.add(
        event("bulk_expiry", to=[events.Recipient("user", str(person_id))], channels=("inapp",))
    )
    send(acx, b.admin)
    sent = [d for a, d in acx.audit(b.org_id) if a == "notifications.reminders_sent"]
    assert len(sent) == 1
    assert sent[0]["counts"]["sent"] == 1


def test_sending_nothing_writes_nothing(acx: Acx, buyer: Buyer) -> None:
    body = send(acx, buyer.admin).json()
    assert body == {
        "events": 0,
        "sent": 0,
        "pending_provider": 0,
        "failed": 0,
        "skipped": 0,
        "attempts_exhausted": 0,
        "note": body["note"],
    }


# -- who may send ------------------------------------------------------------------------


def test_the_super_admin_may_send(acx: Acx, buyer: Buyer) -> None:
    assert "notifications.send" in acx.perms(buyer, buyer.admin_id)
    assert send(acx, buyer.admin).status_code == 200


def test_an_ordinary_member_may_not_send(acx: Acx, buyer: Buyer) -> None:
    member_id, member = acx.member(buyer)
    assert "notifications.send" not in acx.perms(buyer, member_id)
    assert send(acx, member).status_code == 403


def test_a_procurement_manager_may_not_send_unless_the_right_is_given(
    acx: Acx, buyer: Buyer
) -> None:
    manager_id, manager = acx.member(buyer, "procurement_manager")
    if "notifications.send" not in acx.perms(buyer, manager_id):
        assert send(acx, manager).status_code == 403
    else:
        assert send(acx, manager).status_code == 200


# -- isolation ---------------------------------------------------------------------------


def test_one_company_cannot_see_another_companys_delivery_log(acx: Acx, source: FakeSource) -> None:
    a, b = acx.buyer(), acx.buyer()
    person_a, _ = acx.member(a)
    source.add(event("delivery", to=[events.Recipient("user", str(person_a))], channels=("inapp",)))
    assert send(acx, a.admin).json()["sent"] == 1
    assert len(log(acx, a.admin)) == 1
    assert log(acx, b.admin) == []


def test_a_reminder_never_reaches_another_companys_person(acx: Acx, source: FakeSource) -> None:
    a, b = acx.buyer(), acx.buyer()
    person_b, headers_b = acx.member(b)
    source.add(
        event("low_stock", to=[events.Recipient("user", str(person_b))], channels=("inapp",))
    )
    assert send(acx, a.admin).json()["failed"] == 1  # refused: not a user of company A
    assert inbox(acx, headers_b) == []


def test_the_database_refuses_a_log_row_in_another_company(acx: Acx) -> None:
    a, b = acx.buyer(), acx.buyer()
    with pytest.raises(DBAPIError, match="row-level security"):
        with tenant_session(org_id=a.org_id, org_kind=OrgKind.BUYER) as db:
            db.execute(
                text(
                    "INSERT INTO notification_deliveries (id, org_id, event_kind, event_key,"
                    " recipient_kind, recipient_id, channel, status, title, priority)"
                    " VALUES (:i, :o, 'delivery', 'k', 'user', 'x', 'inapp', 'sent', 't', 'low')"
                ),
                {"i": uuid.uuid4(), "o": b.org_id},
            )


def test_the_database_refuses_a_delivered_claim_without_an_inbox_row(acx: Acx) -> None:
    """Only an in-app row that really exists may be marked `sent` with a notification."""
    b = acx.buyer()
    with pytest.raises(DBAPIError, match="ck_notification_deliveries_inapp"):
        with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER) as db:
            db.execute(
                text(
                    "INSERT INTO notification_deliveries (id, org_id, event_kind, event_key,"
                    " recipient_kind, recipient_id, channel, status, title, priority,"
                    " notification_id) VALUES (:i, :o, 'delivery', 'k', 'user', 'x', 'email',"
                    " 'pending_provider', 't', 'low', :n)"
                ),
                {"i": uuid.uuid4(), "o": b.org_id, "n": uuid.uuid4()},
            )


def test_the_delivery_interface_is_available_to_a_module(acx: Acx, source: FakeSource) -> None:
    """A later job will call delivery.send itself, not through the endpoint."""
    b = acx.buyer()
    person_id, person = acx.member(b)
    source.add(
        event("rfq_deadline", to=[events.Recipient("user", str(person_id))], channels=("inapp",))
    )
    actor = Principal(user_id=b.admin_id, org_id=b.org_id, org_kind=OrgKind.BUYER)
    with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER, user_id=b.admin_id) as db:
        result = delivery.send(db, actor)
    assert result["sent"] == 1
    assert inbox(acx, person) == ["RFQ quotation deadline - REF-1"]
