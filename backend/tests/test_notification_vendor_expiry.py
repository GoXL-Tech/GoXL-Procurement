"""The eleventh reminder event: a vendor's certificate about to expire (founder V10).

The Vendors module (Aarya) already finds the certificates — the 30-day window, how often a
reminder repeats, its priority, who is alerted and the vendor's own alert settings are all
hers and are not repeated here. What the Notification Center adds is the event itself:
`vendor_doc_expiry` ("Vendor certificate expiry") is listed among the reminder events, the
two CHECK constraints accept it, and from there the rules, Upcoming Events, the summaries,
sending and the Sent Log treat it like any other event.

These tests therefore check the seam: that her source really registers, that the database
stores the new event without disturbing the ten a company has already saved, that a
reminder reaches the people the company chose and is logged honestly, that only an
authorised buyer user can send it, and that nothing crosses a company boundary. The last
test checks the vendor-team half of V10 at the service level, because the Notification
Center's own endpoints are buyer-only and this change does not open them to vendors.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind, Principal
from app.modules.vendors import expiry
from app.platform.notifications import events, rules
from app.platform.notifications.clock import business_day
from tests.access_harness import Acx, Buyer
from tests.vendor_helpers import Vendor, approved_relationship, buyer, staff, upload_doc

API = "/api/v1"
EVENTS = f"{API}/notifications/events"
SEND = f"{EVENTS}/send"
RULES = f"{API}/notifications/rules"
LOG = f"{API}/notifications/deliveries"
KIND = "vendor_doc_expiry"
LABEL = "Vendor certificate expiry"


def certificate(acx: Acx, v: Vendor, title: str, days: int) -> dict[str, Any]:
    """One of the vendor's certificates, expiring `days` from the Indian day (or expired)."""
    r = upload_doc(
        acx,
        v,
        "certificate",
        title=title,
        valid_until=expiry._today() + dt.timedelta(days=days),
    )
    assert r.status_code == 201, r.text
    return dict(r.json())


def upcoming(acx: Acx, h: dict[str, str], **params: Any) -> list[dict[str, Any]]:
    r = acx.client.get(EVENTS, headers=h, params=params)
    assert r.status_code == 200, r.text
    return list(r.json())


def ours(listed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [e for e in listed if e["kind"] == KIND]


def log_rows(acx: Acx, h: dict[str, str], **params: Any) -> list[dict[str, Any]]:
    r = acx.client.get(LOG, headers=h, params=params)
    assert r.status_code == 200, r.text
    return list(r.json()["items"])


def put_rules(acx: Acx, h: dict[str, str], body: dict[str, Any]) -> Any:
    return acx.client.put(RULES, json=body, headers=h)


@pytest.fixture(scope="module")
def pair(acx: Acx) -> tuple[Buyer, Vendor, str]:
    """A buyer company with one fully approved vendor."""
    return approved_relationship(acx)


# -- Part A: the event is registered ------------------------------------------------------


def test_the_notification_center_lists_the_new_event(
    acx: Acx, pair: tuple[Buyer, Vendor, str]
) -> None:
    b, _, _ = pair
    assert rules.EVENTS[KIND] == LABEL
    # It goes last, so the ten the prototype shows keep their order.
    assert list(rules.EVENTS)[-1] == KIND
    assert len(rules.EVENTS) == 11

    offered = acx.client.get(f"{RULES}/options", headers=b.admin).json()["events"]
    assert {"id": KIND, "label": LABEL} in offered
    # A company that has never saved anything watches it, like every other event.
    assert acx.client.get(RULES, headers=b.admin).json()["events"][KIND] is True


def test_the_vendors_module_is_the_source_of_the_new_event(
    acx: Acx, pair: tuple[Buyer, Vendor, str]
) -> None:
    """Aarya's source refused to register while the event was unknown; now it does."""
    b, _, _ = pair
    assert expiry.REGISTERED is True
    assert expiry.register() is True  # registering again is harmless
    assert events.registered_kinds()[KIND] == "vendors"
    # ...so the screen no longer reports the event as having no source.
    summary = acx.client.get(f"{EVENTS}/summary", headers=b.admin).json()
    assert KIND not in summary["event_types_without_a_source"]


def test_the_founders_thirty_day_window_is_untouched() -> None:
    """This change must not move V10's month. The weekly-then-daily rhythm and the
    priority are checked through the real pipeline, two tests below."""
    assert expiry.ALERT_DAYS == 30
    assert expiry.EVENT == KIND


# -- Part B: the database --------------------------------------------------------------


def test_the_two_constraints_accept_the_new_event(acx: Acx) -> None:
    b = acx.buyer()
    # Saving the rules through the real path writes a notification_rule_events row.
    assert put_rules(acx, b.admin, {"events": {KIND: True}}).status_code == 200
    with owner_engine().connect() as conn:
        saved = conn.execute(
            text(
                "SELECT enabled FROM notification_rule_events WHERE org_id = :o AND event_type = :e"
            ),
            {"o": b.org_id, "e": KIND},
        ).scalar_one()
    assert saved is True

    with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER) as db:
        db.execute(
            text(
                "INSERT INTO notification_deliveries (id, org_id, event_kind, event_key,"
                " recipient_kind, recipient_id, channel, status, title, priority)"
                " VALUES (:i, :o, :k, 'cert:1', 'user', 'x', 'inapp', 'sent', 't', 'high')"
            ),
            {"i": uuid.uuid4(), "o": b.org_id, "k": KIND},
        )


def test_an_unknown_event_type_is_still_refused_by_the_database(acx: Acx) -> None:
    """The constraints were widened by one event, not dropped."""
    b = acx.buyer()
    assert put_rules(acx, b.admin, {"events": {KIND: True}}).status_code == 200
    for table, values in (
        (
            "notification_rule_events (org_id, event_type)",
            "(:o, 'vendor_doc_expiries')",  # nearly right, and still refused
        ),
        (
            "notification_deliveries (id, org_id, event_kind, event_key, recipient_kind,"
            " recipient_id, channel, status, title, priority)",
            "(:i, :o, 'made_up', 'k', 'user', 'x', 'inapp', 'sent', 't', 'high')",
        ),
    ):
        with (
            pytest.raises(DBAPIError),
            tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER) as db,
        ):
            db.execute(
                text(f"INSERT INTO {table} VALUES {values}"),  # noqa: S608
                {"i": uuid.uuid4(), "o": b.org_id},
            )
    # The rules the company did save are still there.
    assert acx.client.get(RULES, headers=b.admin).json()["events"][KIND] is True


def test_the_ten_saved_events_keep_their_setting(acx: Acx) -> None:
    """Adding an event must not disturb what a company already answered for."""
    b = acx.buyer()
    assert (
        put_rules(acx, b.admin, {"events": {"low_stock": False, "gst_risk": False}}).status_code
        == 200
    )
    assert put_rules(acx, b.admin, {"events": {KIND: False}}).status_code == 200

    saved = acx.client.get(RULES, headers=b.admin).json()["events"]
    assert saved["low_stock"] is False and saved["gst_risk"] is False
    assert saved[KIND] is False
    assert all(saved[e] is True for e in rules.EVENTS if e not in {"low_stock", "gst_risk", KIND})
    # And it can be switched back on on its own.
    assert put_rules(acx, b.admin, {"events": {KIND: True}}).status_code == 200
    back = acx.client.get(RULES, headers=b.admin).json()["events"]
    assert back[KIND] is True and back["low_stock"] is False


# -- Part C: the reminder itself -------------------------------------------------------


def test_an_expiring_certificate_reaches_the_companys_chosen_managers(acx: Acx) -> None:
    b, v, rel = approved_relationship(acx)
    manager_id, manager = acx.member(b, "ceo")
    r = acx.client.put(
        f"{API}/vendors/alert-settings", json={"users": [str(manager_id)]}, headers=b.admin
    )
    assert r.status_code == 200, r.text

    soon = certificate(acx, v, "ISO 9001", 5)  # inside the last week: high priority
    weekly = certificate(acx, v, "ISO 14001", 16)  # a weekly reminder falls due today
    certificate(acx, v, "Factory licence", 20)  # due in the window, but not today

    listed = ours(upcoming(acx, b.admin))
    assert {e["reference"] for e in listed} == {soon["id"], weekly["id"]}
    high = next(e for e in listed if e["reference"] == soon["id"])
    assert high["label"] == LABEL
    assert high["title"] == "Certificate: ISO 9001 expires in 5 days"
    assert high["priority"] == "high"
    assert high["due_date"] == str(expiry._today() + dt.timedelta(days=5))
    assert high["recipients"] == [{"kind": "user", "id": str(manager_id), "name": None}]
    assert high["key"].startswith(f"vendor_doc:{rel}:{soon['id']}:")
    assert next(e for e in listed if e["reference"] == weekly["id"])["priority"] == "medium"

    # The summary counts it under its own event type.
    summary = acx.client.get(f"{EVENTS}/summary", headers=b.admin).json()
    assert summary["by_kind"][KIND] == 2

    sent = acx.client.post(SEND, json={"kinds": [KIND]}, headers=b.admin)
    assert sent.status_code == 200, sent.text
    body = sent.json()
    # Two reminders, each on the in-app inbox (delivered) and e-mail (no provider).
    assert body["events"] == 2 and body["sent"] == 2 and body["pending_provider"] == 2
    assert body["failed"] == 0

    inbox = acx.client.get(f"{API}/notifications", headers=manager).json()["items"]
    assert "Certificate: ISO 9001 expires in 5 days" in [i["title"] for i in inbox]

    rows = log_rows(acx, b.admin, kind=KIND)
    assert len(rows) == 4
    assert {r["event_label"] for r in rows} == {LABEL}
    assert {(r["channel"], r["status"], r["delivered"]) for r in rows} == {
        ("inapp", "sent", True),
        ("email", "pending_provider", False),
    }
    email = next(r for r in rows if r["channel"] == "email")
    assert "no email provider is connected" in email["waiting_reason"]
    # The day stamped on the row is the Indian business day, as everywhere else.
    assert {r["sent_on"] for r in rows} == {str(business_day())}

    # Duplicate prevention: asking again on the same day sends nothing again.
    again = acx.client.post(SEND, json={"kinds": [KIND]}, headers=b.admin).json()
    assert again["sent"] == 0 and again["skipped"] == 4
    assert len(log_rows(acx, b.admin, kind=KIND)) == 4


def test_an_already_expired_certificate_is_still_reported(acx: Acx) -> None:
    b, v, _ = approved_relationship(acx)
    gone = certificate(acx, v, "ISO 9001", -3)
    listed = ours(upcoming(acx, b.admin))
    assert [(e["title"], e["priority"]) for e in listed] == [
        ("Certificate: ISO 9001 expired", "high")
    ]
    assert listed[0]["reference"] == gone["id"]


def test_a_company_that_switches_the_event_off_is_not_reminded(acx: Acx) -> None:
    b, v, _ = approved_relationship(acx)
    certificate(acx, v, "ISO 9001", 5)
    assert ours(upcoming(acx, b.admin))  # on by default

    assert put_rules(acx, b.admin, {"events": {KIND: False}}).status_code == 200
    assert ours(upcoming(acx, b.admin)) == []
    assert acx.client.post(SEND, json={}, headers=b.admin).json()["events"] == 0
    # The other events are untouched by that choice.
    assert acx.client.get(RULES, headers=b.admin).json()["events"]["bill_due"] is True


# -- Part D: who may see and send it ---------------------------------------------------


def test_sending_a_certificate_reminder_needs_the_send_permission(acx: Acx) -> None:
    b, v, _ = approved_relationship(acx)
    certificate(acx, v, "ISO 9001", 5)
    viewer = staff(acx, b, "vendors.view")
    assert acx.client.get(EVENTS, headers=viewer).status_code == 200  # reading is open
    assert acx.client.post(SEND, json={}, headers=viewer).status_code == 403
    assert acx.client.post(SEND, json={}, headers=b.admin).status_code == 200


def test_the_vendor_account_cannot_reach_the_buyers_notification_center(acx: Acx) -> None:
    """The screen stays buyer-only: a vendor sees none of the buyer's reminder data."""
    b, v, _ = approved_relationship(acx)
    certificate(acx, v, "ISO 9001", 5)
    assert acx.client.post(SEND, json={}, headers=b.admin).status_code == 200
    for path in (
        EVENTS,
        f"{EVENTS}/summary",
        RULES,
        f"{RULES}/options",
        LOG,
        f"{API}/notifications/dashboard",
    ):
        assert acx.client.get(path, headers=v.h).status_code == 403, path
    assert acx.client.post(SEND, json={}, headers=v.h).status_code == 403
    assert acx.client.put(RULES, json={"events": {KIND: False}}, headers=v.h).status_code == 403
    # Its own inbox still works; it just holds nothing of the buyer's reminders.
    mine = acx.client.get(f"{API}/notifications", headers=v.h)
    assert mine.status_code == 200
    assert all(i["event_type"] != KIND for i in mine.json()["items"])


def test_one_company_never_sees_another_companys_vendor_certificates(acx: Acx) -> None:
    a, v, rel = approved_relationship(acx)
    other = buyer(acx)  # licensed for vendors, but does not work with this vendor
    certificate(acx, v, "ISO 9001", 5)

    assert ours(upcoming(acx, a.admin))
    assert ours(upcoming(acx, other.admin)) == []
    assert acx.client.post(SEND, json={"kinds": [KIND]}, headers=a.admin).json()["sent"] >= 1
    assert log_rows(acx, other.admin, kind=KIND) == []
    assert all(rel not in r["event_key"] for r in log_rows(acx, other.admin))


# -- Part E: the vendor's own team (V10, second level) ---------------------------------


def test_the_vendors_own_team_is_addressed_inside_the_vendors_account(acx: Acx) -> None:
    """V10's second level. The source produces the vendor-team reminder correctly, with
    the vendor's own roles as recipients and only the vendor's own documents in scope.

    It is checked here through `events.collect`, not over HTTP, because every Notification
    Center endpoint is buyer-only and this change deliberately does not open one for
    vendor accounts (see the module specification).
    """
    _, v, _ = approved_relationship(acx)
    _, other_vendor, _ = approved_relationship(acx)
    mine = certificate(acx, v, "ISO 9001", 5)
    certificate(acx, other_vendor, "Somebody else's", 5)

    acting = Principal(
        user_id=v.user_id, org_id=v.org_id, org_kind=OrgKind.VENDOR, permissions=frozenset()
    )
    with tenant_session(org_id=v.org_id, org_kind=OrgKind.VENDOR, user_id=v.user_id) as db:
        collected = events.collect(db, acting, kinds=[KIND])

    assert len(collected) == 1
    event, channels = collected[0]
    assert event.kind == KIND
    assert event.reference == mine["id"]  # only its own document
    assert event.title == "Certificate: ISO 9001 expires in 5 days"
    assert "Vendor Portal" in event.message
    assert [(r.kind, r.id) for r in event.recipients] == [
        ("role", "vendor_admin"),
        ("role", "vendor"),
    ]
    assert channels == ("inapp", "email")
    assert event.key == f"vendor_doc:{mine['id']}:{business_day().isoformat()}"
