"""One company's automatic reminders (`company_reminders.remind_company`).

Most tests call the task as the scheduler does, in the company's own tenant context; the
last ones go through the scheduler itself.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import text

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind
from app.platform.jobs.public import Daily, company_task, run_due, scheduled, unschedule
from app.platform.notifications import delivery, events
from app.platform.notifications import public as notif
from app.platform.notifications.clock import business_day
from app.platform.notifications.company_reminders import TASK, remind_company
from tests.access_harness import Acx, Buyer
from tests.test_notification_events import ALL_KINDS, FakeSource, event, inbox, log, send

RULES = "/api/v1/notifications/rules"


@pytest.fixture
def source() -> Iterator[FakeSource]:
    """A source of a platform module, which needs no licence."""
    fake = FakeSource()
    notif.register_source("workflow.test", ALL_KINDS, fake.give)
    yield fake
    notif.unregister_source("workflow.test")


@pytest.fixture
def optional_source() -> Iterator[FakeSource]:
    """A source of an optional module that, like some real ones, checks no licence."""
    fake = FakeSource()
    notif.register_source("refmod.test", ALL_KINDS, fake.give)
    yield fake
    notif.unregister_source("refmod.test")


def run(org_id: uuid.UUID) -> None:
    with tenant_session(org_id=org_id, org_kind=OrgKind.BUYER) as db:
        remind_company(db, org_id)


def rules(acx: Acx, b: Buyer, **change: Any) -> None:
    r = acx.client.put(RULES, json=change, headers=b.admin)
    assert r.status_code == 200, r.text


def person(acx: Acx, b: Buyer) -> tuple[events.Recipient, dict[str, str]]:
    user_id, headers = acx.member(b)
    return events.Recipient("user", str(user_id)), headers


def sent_audits(org_id: uuid.UUID) -> list[Any]:
    with owner_engine().connect() as conn:
        return list(
            conn.execute(
                text(
                    "SELECT actor_user_id, actor_org_id, data FROM audit_events"
                    " WHERE org_id = :o AND action = 'notifications.reminders_sent' ORDER BY id"
                ),
                {"o": org_id},
            )
        )


# -- what is sent -------------------------------------------------------------------------


def test_auto_scan_on_sends_with_nobody_signed_in(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    to, headers = person(acx, b)
    source.add(event("bill_due", to=[to], channels=("inapp", "email", "sms")))
    rules(acx, b, auto_scan=True)
    run(b.org_id)

    assert len(inbox(acx, headers)) == 1
    by_channel = {r["channel"]: r for r in log(acx, b.admin)}
    assert by_channel["inapp"]["status"] == "sent"
    # Nothing is claimed on channels that have no provider.
    assert by_channel["email"]["status"] == by_channel["sms"]["status"] == "pending_provider"


def test_auto_scan_off_reads_and_sends_nothing(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    to, headers = person(acx, b)
    source.add(event("bill_due", to=[to]))
    rules(acx, b, auto_scan=False)
    run(b.org_id)

    assert source.contexts == []
    assert log(acx, b.admin) == [] and inbox(acx, headers) == []


def test_the_companys_own_rules_decide(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    to, _ = person(acx, b)
    source.add(
        event("bill_due", to=[to], channels=("inapp", "email")),
        event("delivery", to=[to], channels=("inapp", "email")),
    )
    rules(acx, b, events={"delivery": False}, channels={"email": False}, lead_days={"bill": 9})
    run(b.org_id)

    assert [(r["event_kind"], r["channel"]) for r in log(acx, b.admin)] == [("bill_due", "inapp")]
    assert source.contexts[0].lead_days["bill"] == 9


# -- the right company, licensed and active -------------------------------------------------


def test_only_the_company_of_the_run_is_touched(acx: Acx, source: FakeSource) -> None:
    mine, other = acx.buyer(), acx.buyer()
    to, _ = person(acx, mine)
    stranger, stranger_headers = person(acx, other)
    source.add(event("bill_due", to=[to, stranger], channels=("inapp",)))
    run(mine.org_id)

    # The other company's person cannot be reached from here, and its log stays empty.
    assert {r["recipient"]["id"]: r["status"] for r in log(acx, mine.admin)} == {
        to.id: "sent",
        stranger.id: "failed",
    }
    assert inbox(acx, stranger_headers) == [] and log(acx, other.admin) == []


def test_another_companys_id_in_the_wrong_context_does_nothing(
    acx: Acx, source: FakeSource
) -> None:
    mine, other = acx.buyer(), acx.buyer()
    with tenant_session(org_id=mine.org_id, org_kind=OrgKind.BUYER) as db:
        remind_company(db, other.org_id)
    assert source.contexts == []


def test_a_module_without_a_licence_is_not_asked(acx: Acx, optional_source: FakeSource) -> None:
    b = acx.buyer()
    to, _ = person(acx, b)
    optional_source.add(event("low_stock", to=[to], channels=("inapp",)))
    run(b.org_id)
    assert optional_source.contexts == [] and log(acx, b.admin) == []

    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO organisation_entitlements (org_id, capability_id, source)"
                " VALUES (:o, 'refmod.basic', 'test')"
            ),
            {"o": b.org_id},
        )
    run(b.org_id)
    assert [r["event_kind"] for r in log(acx, b.admin)] == ["low_stock"]


def test_an_inactive_company_is_skipped(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    with owner_engine().begin() as conn:
        conn.execute(
            text("UPDATE organisations SET status = 'suspended' WHERE id = :o"), {"o": b.org_id}
        )
    run(b.org_id)
    assert source.contexts == []


# -- who sent it --------------------------------------------------------------------------


def test_the_system_is_recorded_and_never_a_person(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    to, _ = person(acx, b)
    source.add(event("bill_due", to=[to], channels=("inapp",)))
    run(b.org_id)

    [row] = log(acx, b.admin)
    assert row["requested_by"] is None
    [entry] = sent_audits(b.org_id)
    assert entry.actor_user_id is None and entry.actor_org_id is None
    assert entry.data["automatic"] is True and entry.data["counts"]["sent"] == 1


# -- running again, retrying, and a person pressing Send --------------------------------------


def test_running_again_sends_and_records_nothing_new(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    to, headers = person(acx, b)
    source.add(event("bill_due", to=[to]))
    for _ in range(3):
        run(b.org_id)
    assert len(inbox(acx, headers)) == 1
    assert len(log(acx, b.admin)) == 2  # in-app and e-mail, once each
    assert len(sent_audits(b.org_id)) == 1


def test_a_failure_is_tried_three_times_and_no_more(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    nobody = events.Recipient("user", str(uuid.uuid4()))
    source.add(event("bill_due", to=[nobody], channels=("inapp",)))
    for _ in range(delivery.MAX_ATTEMPTS + 2):
        run(b.org_id)
    [row] = log(acx, b.admin)
    assert (row["status"], row["attempts"]) == ("failed", delivery.MAX_ATTEMPTS)


def test_manual_send_and_the_automatic_run_never_repeat_each_other(
    acx: Acx, source: FakeSource
) -> None:
    b = acx.buyer()
    to, headers = person(acx, b)
    source.add(event("bill_due", to=[to], channels=("inapp",)))
    assert send(acx, b.admin).json()["sent"] == 1
    run(b.org_id)
    assert len(inbox(acx, headers)) == 1
    [row] = log(acx, b.admin)
    assert row["requested_by"] == str(b.admin_id)  # still the person who really sent it

    source.add(event("delivery", to=[to], channels=("inapp",)))
    run(b.org_id)
    again = send(acx, b.admin).json()
    assert (again["sent"], again["skipped"]) == (0, 2)
    # A person can still send for a company whose automatic reminders are off.
    rules(acx, b, auto_scan=False)
    source.add(event("po_ack", to=[to], channels=("inapp",)))
    assert send(acx, b.admin).json()["sent"] == 1


def test_the_same_reminder_recorded_at_the_same_moment_is_skipped(
    acx: Acx, source: FakeSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A person and the automatic run both looked before either wrote. The second one must
    not lose the whole run to the unique key."""
    b = acx.buyer()
    to, headers = person(acx, b)
    source.add(event("bill_due", to=[to], channels=("inapp",)))
    run(b.org_id)
    monkeypatch.setattr(delivery, "_existing", lambda *a, **k: None)
    body = send(acx, b.admin).json()
    assert (body["sent"], body["skipped"]) == (0, 1)
    assert len(inbox(acx, headers)) == 1 and len(log(acx, b.admin)) == 1


# -- the scheduler ------------------------------------------------------------------------


def test_the_real_scheduler_can_run_it(acx: Acx, source: FakeSource) -> None:
    b = acx.buyer()
    to, headers = person(acx, b)
    source.add(event("bill_due", to=[to], channels=("inapp",)))
    # Only this company keeps automatic reminders on for the shared fake source.
    name = f"test.reminders.{uuid.uuid4().hex[:6]}"

    def only_this_one(db: Any, org_id: uuid.UUID) -> None:
        if org_id == b.org_id:
            remind_company(db, org_id)

    company_task(name, Daily(at="00:00"), only_this_one)
    try:
        assert name in run_due(only=name).ran
    finally:
        unschedule(name)
    assert len(inbox(acx, headers)) == 1
    assert log(acx, b.admin)[0]["sent_on"] == business_day().isoformat()


def test_it_is_scheduled_daily_at_nine_india_time() -> None:
    [row] = [s for s in scheduled() if s["name"] == TASK]
    assert (row["when"], row["kind"]) == ("daily at 09:00 IST", "company_task")
