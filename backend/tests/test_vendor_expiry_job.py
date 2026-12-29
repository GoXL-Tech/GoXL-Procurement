"""The automatic certificate-expiry reminder a vendor gets in its own inbox (V10).

Real vendors, real documents and the real job runner. Aarya's rules decide **what** is due
and **when** — the 30-day window, weekly until the last seven days and daily after, the
high priority inside those seven days, the Indian business day. This suite pins that the
Notification Center carries her answer to the right people and to nobody else, and that
running the job again changes nothing.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

import pytest
from sqlalchemy import text

from app import cli
from app.core.db import owner_engine
from app.core.registry_state import get_registry, set_registry
from app.modules.vendors import expiry
from app.platform.jobs.public import JobEnvelope, JobOutcome, run_job, scheduled
from app.platform.notifications import ports
from app.platform.notifications.vendor_expiry_job import JOB
from tests.access_harness import Acx, Buyer
from tests.test_rfq import API
from tests.vendor_helpers import Vendor, approved_relationship, upload_doc

EVENT = "vendor_doc_expiry"


def certificate(acx: Acx, v: Vendor, title: str, days: int) -> dict[str, Any]:
    """One of the vendor's documents, expiring `days` from the Indian business day."""
    r = upload_doc(
        acx, v, "certificate", title=title, valid_until=expiry._today() + dt.timedelta(days=days)
    )
    assert r.status_code == 201, r.text
    return dict(r.json())


def run(b: Buyer) -> JobOutcome:
    return run_job(JobEnvelope(name=JOB, org_id=b.org_id))


def inbox(acx: Acx, v: Vendor) -> list[dict[str, Any]]:
    r = acx.client.get(f"{API}/notifications", headers=v.h)
    assert r.status_code == 200, r.text
    return [i for i in r.json()["items"] if i["event_type"] == EVENT]


def rows_for(org_id: uuid.UUID) -> int:
    with owner_engine().connect() as conn:
        return int(
            conn.execute(
                text("SELECT count(*) FROM notifications WHERE org_id = :o AND event_type = :e"),
                {"o": org_id, "e": EVENT},
            ).scalar_one()
        )


@pytest.fixture
def pair(acx: Acx) -> tuple[Buyer, Vendor, str]:
    return approved_relationship(acx)


# -- Aarya's rules, carried not rewritten -----------------------------------------------------


def test_a_certificate_expiring_in_thirty_days_reaches_the_vendors_team(
    acx: Acx, pair: tuple[Buyer, Vendor, str]
) -> None:
    b, v, _ = pair
    certificate(acx, v, "ISO 9001", 30)
    assert run(b) is JobOutcome.DONE

    [alert] = inbox(acx, v)
    assert "ISO 9001" in alert["title"] and "30 days" in alert["title"]
    assert "Vendor Portal" in alert["body"]
    assert alert["kind"] == "info"  # 30 days out is not high priority
    assert alert["link_path"] == "/portal/documents"


def test_the_weekly_and_daily_rhythm_is_hers(acx: Acx, pair: tuple[Buyer, Vendor, str]) -> None:
    """Her source decides which days are due; this only delivers what it returns."""
    b, v, _ = pair
    due_weekly = certificate(acx, v, "Weekly one", 16)  # 16 % 7 == 2: a weekly reminder
    due_daily = certificate(acx, v, "Daily one", 5)  # inside the last seven days
    certificate(acx, v, "Quiet one", 20)  # in the window, but not due today
    assert run(b) is JobOutcome.DONE

    titles = {a["title"] for a in inbox(acx, v)}
    assert any(due_weekly["title"] in t for t in titles)
    assert any(due_daily["title"] in t for t in titles)
    assert not any("Quiet one" in t for t in titles)


def test_the_last_seven_days_are_high_priority_and_ask_for_action(
    acx: Acx, pair: tuple[Buyer, Vendor, str]
) -> None:
    b, v, _ = pair
    certificate(acx, v, "Expiring now", 3)
    assert run(b) is JobOutcome.DONE

    [alert] = inbox(acx, v)
    assert alert["kind"] == "action"  # high priority inside the last seven days
    assert "3 days" in alert["title"]


def test_an_expired_certificate_is_still_chased(acx: Acx, pair: tuple[Buyer, Vendor, str]) -> None:
    b, v, _ = pair
    certificate(acx, v, "Lapsed", -4)
    assert run(b) is JobOutcome.DONE

    [alert] = inbox(acx, v)
    assert alert["title"].endswith("expired") and alert["kind"] == "action"


def test_a_document_with_no_expiry_date_is_never_chased(
    acx: Acx, pair: tuple[Buyer, Vendor, str]
) -> None:
    b, v, _ = pair
    assert upload_doc(acx, v, "certificate", title="No expiry recorded").status_code == 201
    assert run(b) is JobOutcome.DONE
    assert inbox(acx, v) == []


# -- the right people, and nobody else ---------------------------------------------------------


def test_the_whole_vendor_team_is_told(acx: Acx, pair: tuple[Buyer, Vendor, str]) -> None:
    b, v, _ = pair
    colleague = acx.client.post(
        f"{API}/vendors/me/team",
        json={"full_name": "Second Person", "email": f"c{uuid.uuid4().hex[:8]}@example.com"},
        headers=v.h,
    )
    assert colleague.status_code == 201, colleague.text
    certificate(acx, v, "ISO 9001", 3)
    assert run(b) is JobOutcome.DONE

    assert rows_for(v.org_id) == 2  # the registrant and the colleague, one alert each


def test_another_vendor_is_told_nothing(acx: Acx, pair: tuple[Buyer, Vendor, str]) -> None:
    b, v, _ = pair
    _, other, _ = approved_relationship(acx, b)  # same company, different vendor
    certificate(acx, v, "ISO 9001", 3)
    assert run(b) is JobOutcome.DONE

    assert len(inbox(acx, v)) == 1
    assert inbox(acx, other) == []
    assert rows_for(other.org_id) == 0


def test_a_vendor_of_another_company_is_told_nothing(
    acx: Acx, pair: tuple[Buyer, Vendor, str]
) -> None:
    b, v, _ = pair
    _, theirs, _ = approved_relationship(acx)  # another buying company's vendor
    certificate(acx, v, "ISO 9001", 3)
    certificate(acx, theirs, "Also expiring", 3)
    assert run(b) is JobOutcome.DONE  # only this company's job

    assert len(inbox(acx, v)) == 1
    assert rows_for(theirs.org_id) == 0  # never reached by another company's job


def test_a_disabled_user_is_not_alerted(acx: Acx, pair: tuple[Buyer, Vendor, str]) -> None:
    b, v, _ = pair
    certificate(acx, v, "ISO 9001", 3)  # uploaded first: disabling ends the session
    with owner_engine().begin() as conn:
        conn.execute(text("UPDATE users SET status = 'disabled' WHERE id = :u"), {"u": v.user_id})
    assert run(b) is JobOutcome.DONE

    assert rows_for(v.org_id) == 0  # nobody active: nothing invented


def test_no_alert_is_written_in_the_buying_company(
    acx: Acx, pair: tuple[Buyer, Vendor, str]
) -> None:
    b, v, _ = pair
    certificate(acx, v, "ISO 9001", 3)
    assert run(b) is JobOutcome.DONE

    assert rows_for(v.org_id) == 1
    assert rows_for(b.org_id) == 0  # the vendor's alert belongs to the vendor


# -- running it again ---------------------------------------------------------------------------


def test_running_the_job_again_alerts_nobody_twice(
    acx: Acx, pair: tuple[Buyer, Vendor, str]
) -> None:
    b, v, _ = pair
    certificate(acx, v, "ISO 9001", 3)
    for _ in range(3):
        assert run(b) is JobOutcome.DONE

    assert rows_for(v.org_id) == 1


def test_a_retry_after_a_failure_does_not_duplicate(
    acx: Acx, pair: tuple[Buyer, Vendor, str]
) -> None:
    """A job that raises part way is retried by the queue; the second run must not
    double-alert the vendors the first one reached."""
    b, v, _ = pair
    _, second, _ = approved_relationship(acx, b)
    certificate(acx, v, "ISO 9001", 3)
    certificate(acx, second, "ISO 14001", 3)

    good = ports._vendor_directory
    assert good is not None
    seen: list[uuid.UUID] = []

    def flaky(db: Any, buyer_org_id: uuid.UUID) -> list[uuid.UUID]:
        vendors = good(db, buyer_org_id)
        seen.append(buyer_org_id)
        if len(seen) == 1:
            # First attempt: hand back one vendor, then let the run blow up after it.
            raise RuntimeError("the queue will retry this")
        return vendors

    ports.register_vendor_directory(flaky)
    try:
        with pytest.raises(RuntimeError):
            run(b)
        assert run(b) is JobOutcome.DONE  # the retry
    finally:
        ports.register_vendor_directory(good)

    assert rows_for(v.org_id) == 1 and rows_for(second.org_id) == 1


# -- missing or unlicensed modules fail safely ---------------------------------------------------


def test_without_vendor_management_the_job_is_refused(acx: Acx) -> None:
    plain = acx.buyer()  # a company that was never licensed for vendors
    assert run(plain) is JobOutcome.REFUSED


def test_without_the_vendors_module_nothing_is_sent(
    acx: Acx, pair: tuple[Buyer, Vendor, str]
) -> None:
    b, v, _ = pair
    certificate(acx, v, "ISO 9001", 3)
    good = ports._vendor_directory
    ports.unregister_vendor_directory()
    try:
        assert run(b) is JobOutcome.DONE  # it does nothing, and says nothing went wrong
        assert inbox(acx, v) == []
    finally:
        if good is not None:
            ports.register_vendor_directory(good)


def test_an_unknown_company_is_refused(acx: Acx) -> None:
    assert run_job(JobEnvelope(name=JOB, org_id=uuid.uuid4())) is JobOutcome.REFUSED


# -- the buying company's own reminders are untouched ---------------------------------------------


def test_the_buyers_own_reminders_are_unchanged_by_the_job(
    acx: Acx, pair: tuple[Buyer, Vendor, str]
) -> None:
    """The job sends the vendor's half only. The company's own reminder still waits for a
    person to press send, and its Sent Log still records only what it sent itself."""
    b, v, _ = pair
    certificate(acx, v, "ISO 9001", 3)
    assert run(b) is JobOutcome.DONE

    # The company still sees the event waiting for it, and has sent nothing.
    waiting = acx.client.get(f"{API}/notifications/events", headers=b.admin).json()
    assert any(e["kind"] == EVENT for e in waiting)
    log = acx.client.get(f"{API}/notifications/deliveries", headers=b.admin).json()
    assert log["items"] == [] and log["counters"]["total_sent"] == 0

    # ...and pressing send still works, writing the company's own delivery rows.
    sent = acx.client.post(
        f"{API}/notifications/events/send", json={"kinds": [EVENT]}, headers=b.admin
    )
    assert sent.status_code == 200, sent.text
    after = acx.client.get(f"{API}/notifications/deliveries", headers=b.admin).json()
    assert after["items"], "the buying company's own send still records its deliveries"


def test_the_job_writes_no_delivery_row_of_its_own(
    acx: Acx, pair: tuple[Buyer, Vendor, str]
) -> None:
    """The Sent Log means "what this company sent". The automatic vendor alert is not
    that, and must not appear there."""
    b, v, _ = pair
    certificate(acx, v, "ISO 9001", 3)
    assert run(b) is JobOutcome.DONE

    with owner_engine().connect() as conn:
        for org in (b.org_id, v.org_id):
            assert (
                conn.execute(
                    text("SELECT count(*) FROM notification_deliveries WHERE org_id = :o"),
                    {"o": org},
                ).scalar_one()
                == 0
            )


def test_the_run_is_recorded_in_the_companys_history(
    acx: Acx, pair: tuple[Buyer, Vendor, str]
) -> None:
    b, v, _ = pair
    certificate(acx, v, "ISO 9001", 3)
    assert run(b) is JobOutcome.DONE

    actions = [a for a, _ in acx.audit(b.org_id)]
    assert "notifications.vendor_expiry_reminded" in actions


def test_the_vendor_reads_it_through_its_own_inbox(
    acx: Acx, pair: tuple[Buyer, Vendor, str]
) -> None:
    b, v, _ = pair
    certificate(acx, v, "ISO 9001", 3)
    assert run(b) is JobOutcome.DONE

    [alert] = inbox(acx, v)
    read = acx.client.post(f"{API}/notifications/{alert['id']}/read", headers=v.h)
    assert read.status_code == 200 and read.json()["read"] is True
    # The buying company may not touch a vendor's alert.
    assert (
        acx.client.post(f"{API}/notifications/{alert['id']}/read", headers=b.admin).status_code
        == 404
    )


def test_the_vendor_cannot_reach_the_buyer_only_reminder_screens(
    acx: Acx, pair: tuple[Buyer, Vendor, str]
) -> None:
    """Nothing here opened a buyer-only endpoint to a vendor account."""
    _, v, _ = pair
    for path in ("events", "events/summary", "rules", "deliveries", "dashboard"):
        r = acx.client.get(f"{API}/notifications/{path}", headers=v.h)
        assert r.status_code == 403, f"{path} -> {r.status_code}"


# -- running by itself ----------------------------------------------------------------------------


def test_the_job_is_scheduled_daily_for_every_company() -> None:
    [row] = [s for s in scheduled() if s["name"] == JOB]
    assert (row["when"], row["kind"]) == ("daily at 08:00 IST", "each_company")


def test_the_scheduler_command_really_reaches_the_vendor(
    acx: Acx, pair: tuple[Buyer, Vendor, str]
) -> None:
    """The command is its own process and never calls create_app, so it must join the
    modules itself. Without that the job finds no vendors and still reports success."""
    _, v, _ = pair
    certificate(acx, v, "ISO 9001", 3)
    before = get_registry()
    ports.unregister_vendor_directory()  # as in a fresh process
    try:
        # Its exit code covers every company in the shared test database, so it is not
        # asserted here: what matters is that this vendor was told.
        cli.run_scheduler(["run-scheduler", "--job", JOB])
        assert ports.vendor_directory_available()
    finally:
        cli.wire_modules(before)
        set_registry(before)
    assert len(inbox(acx, v)) == 1


def test_a_company_that_switched_automatic_reminders_off_is_left_out(
    acx: Acx, pair: tuple[Buyer, Vendor, str]
) -> None:
    b, v, _ = pair
    certificate(acx, v, "ISO 9001", 3)
    url = f"{API}/notifications/rules"
    assert acx.client.put(url, json={"auto_scan": False}, headers=b.admin).status_code == 200
    assert run(b) is JobOutcome.DONE
    assert rows_for(v.org_id) == 0

    assert acx.client.put(url, json={"auto_scan": True}, headers=b.admin).status_code == 200
    assert run(b) is JobOutcome.DONE
    assert rows_for(v.org_id) == 1
