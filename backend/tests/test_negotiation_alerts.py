"""The two Negotiation alerts the Notification Center writes (25 Dec 2026).

Real vendors on a real released RFQ, a real shortlist and a real round, and the real relay.
Two different kinds of recipient, and both halves of each rule are pinned here:

* a round starts -> only the vendors **invited to that round** are told, in their own
  company, and nothing about a rate, the internal target or another vendor goes with it;
* a shortlist is proposed -> only the buying company's Engineering Head and Procurement
  Manager are told, and only while it is really waiting for their approval.

A replayed delivery must alert nobody twice, an inactive or missing recipient must simply
not be alerted, and no alert may ever cross a company boundary.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text

from app.core.db import owner_engine, tenant_session
from app.core.events import publish
from app.core.principal import OrgKind
from app.platform.notifications import ports
from app.platform.relay.public import drain
from tests.access_harness import Acx
from tests.test_negotiation import NEG, Negotiating
from tests.test_rfq import API
from tests.vendor_helpers import register

ROUND_EVENT = "negotiation_round_started"
SHORTLIST_EVENT = "negotiation_shortlist_proposed"


@pytest.fixture
def n(acx: Acx) -> Negotiating:
    return Negotiating(acx)


def alerts(acx: Acx, h: dict[str, str], event_type: str | None = None) -> list[dict[str, Any]]:
    """One person's own inbox, newest first."""
    r = acx.client.get(f"{API}/notifications", headers=h)
    assert r.status_code == 200, r.text
    items = list(r.json()["items"])
    return [i for i in items if event_type is None or i["event_type"] == event_type]


def _deactivate(user_id: uuid.UUID) -> None:
    with owner_engine().begin() as conn:
        conn.execute(text("UPDATE users SET status = 'disabled' WHERE id = :u"), {"u": user_id})


def _vendor_user(vendor: Any) -> uuid.UUID:
    with owner_engine().connect() as conn:
        return uuid.UUID(
            str(
                conn.execute(
                    text("SELECT id FROM users WHERE org_id = :o ORDER BY created_at LIMIT 1"),
                    {"o": vendor.org_id},
                ).scalar_one()
            )
        )


# -- a round starts: the invited vendors ------------------------------------------------------


def test_each_invited_vendor_is_told_a_revised_rate_is_asked_for(n: Negotiating) -> None:
    nid = n.opened()
    r = n.round(nid)
    assert r.status_code == 201, r.text
    drain()

    rfq_number = n.q.ready.number if hasattr(n.q.ready, "number") else None
    for vendor in (n.a, n.v_b):
        [alert] = alerts(n.acx, vendor.h, ROUND_EVENT)
        assert alert["kind"] == "action"
        assert "Revised rate asked for" in alert["title"]
        assert "round 1" in alert["title"]
        assert "revised rate" in alert["body"]
        assert alert["link_path"] == "/negotiations/me/requests"
        assert alert["subject_type"] == "negotiation_round"
        if rfq_number:
            assert rfq_number in alert["title"]


def test_the_vendor_is_told_the_deadline_and_nothing_confidential(n: Negotiating) -> None:
    """BR-311: a vendor never learns the internal target, a rate or another vendor."""
    nid = n.opened()
    assert n.round(nid, target_note="Target is Rs 380.00 a bag").status_code == 201
    drain()

    [alert] = alerts(n.acx, n.a.h, ROUND_EVENT)
    # The company's own name is no secret, and its random part can hold any digits.
    with owner_engine().connect() as conn:
        company = conn.execute(
            text("SELECT name FROM organisations WHERE id = :id"), {"id": n.b.org_id}
        ).scalar_one()
    assert company in alert["body"]
    words = f"{alert['title']} {alert['body']}".replace(company, "").lower()
    assert "submit it by" in words  # the deadline is there
    for secret in ("380", "target", "40000", "40500", "rank", "l1", "l2"):
        assert secret not in words, f"{secret!r} must never reach a vendor"
    # ...and nothing naming the other vendor.
    other = n.acx.client.get(f"{API}/notifications", headers=n.v_b.h).json()["items"]
    assert all(str(n.a.org_id) not in str(i) for i in other)


def test_a_vendor_the_payload_names_but_the_round_never_invited_is_told_nothing(
    n: Negotiating,
) -> None:
    """The payload is the publisher's word, not proof.

    An event naming an outsider is delivered as it stands; the alert is written only for
    a vendor whose own context really shows the round, so the outsider gets nothing while
    the two genuinely invited vendors are told.
    """
    outsider = register(n.acx)
    nid = n.opened()
    assert n.round(nid).status_code == 201
    drain()
    round_id = n.requests(n.a)[0]["round_id"]

    # The same event again, with one extra vendor id added to it.
    with tenant_session(org_id=n.b.org_id, org_kind=OrgKind.BUYER, user_id=n.b.admin_id) as db:
        publish(
            db,
            org_id=n.b.org_id,
            module="negotiation",
            event_type="negotiation.round_started",
            version=1,
            payload={
                "negotiation_id": nid,
                "round_id": round_id,
                "rfq_id": str(n.q.rfq_id),
                "rfq_number": "RFQ-FORGED",
                "round_no": 1,
                "kind": "sealed",
                "deadline_at": "2027-01-01T10:00:00+00:00",
                "vendor_org_ids": [str(outsider.org_id), str(n.a.org_id)],
            },
        )
    drain()

    assert alerts(n.acx, outsider.h, ROUND_EVENT) == []
    # ...and the vendor that really was invited still has exactly its one alert.
    assert len(alerts(n.acx, n.a.h, ROUND_EVENT)) == 1


def test_a_replayed_round_event_alerts_nobody_twice(n: Negotiating) -> None:
    nid = n.opened()
    assert n.round(nid).status_code == 201
    drain()
    drain()
    drain()
    assert len(alerts(n.acx, n.a.h, ROUND_EVENT)) == 1


def test_a_second_round_is_its_own_alert(n: Negotiating) -> None:
    """The dedupe key is the round, not the negotiation: round 2 is news again."""
    nid = n.opened()
    assert n.round(nid).status_code == 201
    drain()
    assert n.bid(n.a, 39000).status_code == 200
    assert n.bid(n.v_b, 39500).status_code == 200
    assert n.post(f"/{nid}/rounds/close", h=n.pm).status_code == 200
    assert n.round(nid).status_code == 201
    drain()

    rounds = alerts(n.acx, n.a.h, ROUND_EVENT)
    assert len(rounds) == 2
    assert {"round 1" in a["title"] for a in rounds} == {True, False}


def test_a_vendor_with_no_active_user_is_simply_not_alerted(n: Negotiating) -> None:
    _deactivate(_vendor_user(n.a))
    nid = n.opened()
    assert n.round(nid).status_code == 201
    drain()  # must not raise, and must not invent a recipient

    with owner_engine().connect() as conn:
        rows = conn.execute(
            text("SELECT count(*) FROM notifications WHERE org_id = :o AND event_type = :e"),
            {"o": n.a.org_id, "e": ROUND_EVENT},
        ).scalar_one()
    assert rows == 0
    # The other invited vendor is unaffected.
    assert len(alerts(n.acx, n.v_b.h, ROUND_EVENT)) == 1


def test_without_the_negotiation_reader_no_vendor_is_alerted(n: Negotiating) -> None:
    """The payload alone is never proof: with nothing to verify against, nothing is sent."""
    nid = n.opened()
    reader = ports._vendor_rounds
    ports.unregister_vendor_round_reader()
    try:
        assert n.round(nid).status_code == 201
        drain()
        assert alerts(n.acx, n.a.h, ROUND_EVENT) == []
    finally:
        if reader is not None:
            ports.register_vendor_round_reader(reader)


# -- a shortlist is proposed: the two approvers ------------------------------------------------


def test_the_two_approvers_are_told_a_shortlist_is_waiting(n: Negotiating) -> None:
    nid = n.propose()
    drain()

    for who in (n.eh, n.pm):
        [alert] = alerts(n.acx, who, SHORTLIST_EVENT)
        assert alert["kind"] == "action"
        assert "awaiting approval" in alert["title"].lower()
        assert "waiting for the Engineering and Procurement approvals" in alert["body"]
        assert alert["link_path"] == f"/negotiations/{nid}"
        assert alert["subject_id"] == nid


def test_nobody_else_in_the_company_is_told(n: Negotiating) -> None:
    n.propose()
    drain()
    # The officer who proposed it, and an unrelated member, are not approvers.
    assert alerts(n.acx, n.po, SHORTLIST_EVENT) == []
    assert alerts(n.acx, n.b.admin, SHORTLIST_EVENT) == []


def test_a_shortlist_that_needs_no_approval_alerts_nobody(n: Negotiating, acx: Acx) -> None:
    """The Simple preset approves nothing, so `awaiting_approval` is false."""
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO organisation_settings (org_id, business_model)"
                " VALUES (:o, 'epc') ON CONFLICT (org_id) DO NOTHING"
            ),
            {"o": n.b.org_id},
        )
    r = acx.client.post(f"{API}/organisation/rule-preset", json={"code": "simple"}, headers=n.admin)
    assert r.status_code == 200, r.text
    view = n.get(f"/{n.propose()}").json()
    assert view["approvals"]["skipped"] is True
    drain()

    assert alerts(n.acx, n.eh, SHORTLIST_EVENT) == []
    assert alerts(n.acx, n.pm, SHORTLIST_EVENT) == []


def test_a_replayed_shortlist_event_alerts_nobody_twice(n: Negotiating) -> None:
    n.propose()
    drain()
    drain()
    assert len(alerts(n.acx, n.eh, SHORTLIST_EVENT)) == 1


def test_a_disabled_approver_is_not_alerted(n: Negotiating, acx: Acx) -> None:
    uid, _ = acx.member(n.b, "engineering_head")
    _deactivate(uid)
    n.propose()
    drain()

    with owner_engine().connect() as conn:
        for_disabled = conn.execute(
            text(
                "SELECT count(*) FROM notifications WHERE recipient_user_id = :u"
                " AND event_type = :e"
            ),
            {"u": uid, "e": SHORTLIST_EVENT},
        ).scalar_one()
    assert for_disabled == 0
    # The active Engineering Head still gets it.
    assert len(alerts(n.acx, n.eh, SHORTLIST_EVENT)) == 1


# -- nothing crosses a company boundary --------------------------------------------------------


def test_no_alert_reaches_another_company(n: Negotiating, acx: Acx) -> None:
    other = acx.buyer()
    nid = n.opened()
    assert n.round(nid).status_code == 201
    drain()

    assert alerts(acx, other.admin) == []
    with owner_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT org_id, count(*) FROM notifications WHERE event_type IN (:a, :b)"
                " GROUP BY org_id"
            ),
            {"a": ROUND_EVENT, "b": SHORTLIST_EVENT},
        ).all()
    reached = {r[0] for r in rows}
    assert other.org_id not in reached
    # Each vendor's alert is in that vendor's own company, never in the buyer's.
    assert n.a.org_id in reached and n.v_b.org_id in reached
    assert n.b.org_id in reached  # the shortlist alert, which is the buyer's own


def test_the_vendors_alert_is_written_in_its_own_company(n: Negotiating) -> None:
    """Each vendor's alert belongs to that vendor's company, never to the buyer's."""
    nid = n.opened()
    assert n.round(nid).status_code == 201
    drain()

    with owner_engine().connect() as conn:
        counts = dict(
            conn.execute(
                text(
                    "SELECT org_id, count(*) FROM notifications WHERE event_type = :e"
                    " AND org_id = ANY (:orgs) GROUP BY org_id"
                ),
                {"e": ROUND_EVENT, "orgs": [n.a.org_id, n.v_b.org_id, n.b.org_id]},
            ).all()
        )
    assert counts.get(n.a.org_id) == 1 and counts.get(n.v_b.org_id) == 1
    assert n.b.org_id not in counts  # the buying company gets no copy of a vendor's alert


def test_the_vendor_reads_its_alert_through_its_own_inbox(n: Negotiating) -> None:
    """The alert is an ordinary notification: the vendor's own endpoints serve it."""
    nid = n.opened()
    assert n.round(nid).status_code == 201
    drain()

    summary = n.acx.client.get(f"{API}/notifications/summary", headers=n.a.h)
    assert summary.status_code == 200
    assert summary.json()["unread"] >= 1
    [alert] = alerts(n.acx, n.a.h, ROUND_EVENT)
    read = n.acx.client.post(f"{API}/notifications/{alert['id']}/read", headers=n.a.h)
    assert read.status_code == 200 and read.json()["read"] is True
    # ...and nobody else may mark it read.
    assert (
        n.acx.client.post(f"{API}/notifications/{alert['id']}/read", headers=n.v_b.h).status_code
        == 404
    )


def test_the_round_still_works_for_the_vendor_after_the_alert(n: Negotiating) -> None:
    """The alert is a side effect, not a gate: the vendor's own screen is unchanged."""
    nid = n.opened()
    assert n.round(nid).status_code == 201
    drain()

    requests = n.requests(n.a)
    assert len(requests) == 1 and requests[0]["round_no"] == 1
    assert n.bid(n.a, 39000).status_code == 200
    assert n.acx.client.get(f"{NEG}/me/requests", headers=n.a.h).status_code == 200


# -- a round closes soon: the vendors that have not bid (2 Jan 2027) --------------------------


def test_a_vendor_that_has_not_bid_is_reminded_in_its_own_inbox(n: Negotiating) -> None:
    from app.modules.negotiation.jobs import JOB
    from app.platform.jobs.public import JobEnvelope, run_job
    from tests.test_negotiation import _nearly_over

    nid = n.opened()
    assert n.round(nid).status_code == 201
    rid = n.requests(n.a)[0]["round_id"]
    assert n.bid(n.a, 39000, rid).status_code == 200
    _nearly_over(rid, 20)
    run_job(JobEnvelope(name=JOB, org_id=n.b.org_id))
    drain()
    drain()
    [sent] = alerts(n.acx, n.v_b.h, "negotiation_round_closing_soon")
    assert "closes soon" in sent["title"] and sent["link_path"] == "/negotiations/me/requests"
    assert "have not sent a revised rate" in sent["body"]
    assert alerts(n.acx, n.a.h, "negotiation_round_closing_soon") == []  # it had bid
    assert alerts(n.acx, n.admin, "negotiation_round_closing_soon") == []  # not the buyer
