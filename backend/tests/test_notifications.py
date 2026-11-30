"""Notification Center: the inbox endpoints, the module interface, and isolation.

Isolation is the point of most of these tests: a person sees only their own alerts, and a
company never sees another company's.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind
from app.platform.notifications import public as notif
from app.platform.notifications.service import InvalidNotification
from tests.access_harness import Acx, Buyer

API = "/api/v1"


def send(
    org_id: uuid.UUID,
    recipient: uuid.UUID,
    *,
    title: str = "Approval waiting",
    kind: str = "action",
    module: str = "workflow",
    event: str = "workflow.approval_step_pending",
    dedupe: str | None = None,
    actor: uuid.UUID | None = None,
    org_kind: OrgKind = OrgKind.BUYER,
    **extra: Any,
) -> uuid.UUID | None:
    """What another back-end module does: send one alert inside its own transaction."""
    with tenant_session(org_id=org_id, org_kind=org_kind, user_id=actor) as db:
        return notif.notify(
            db,
            org_id=org_id,
            recipient_user_id=recipient,
            source_module=module,
            event_type=event,
            title=title,
            kind=kind,
            dedupe_key=dedupe,
            **extra,
        )


def inbox(acx: Acx, headers: dict[str, str], **params: Any) -> dict[str, Any]:
    r = acx.client.get(f"{API}/notifications", headers=headers, params=params)
    assert r.status_code == 200, r.text
    return dict(r.json())


def titles(acx: Acx, headers: dict[str, str], **params: Any) -> list[str]:
    return [i["title"] for i in inbox(acx, headers, **params)["items"]]


@pytest.fixture(scope="module")
def buyer(acx: Acx) -> Buyer:
    return acx.buyer()


# -- the inbox -------------------------------------------------------------------------


def test_new_user_inbox_is_empty(acx: Acx, buyer: Buyer) -> None:
    _, headers = acx.member(buyer)
    assert inbox(acx, headers) == {"items": [], "unread": 0, "next": None}
    assert acx.client.get(f"{API}/notifications/summary", headers=headers).json() == {
        "total": 0,
        "unread": 0,
    }


def test_module_sends_alert_and_person_sees_it(acx: Acx, buyer: Buyer) -> None:
    user_id, headers = acx.member(buyer)
    new_id = send(
        buyer.org_id,
        user_id,
        title="Requisition REQ-1 needs your approval",
        body="Rs 2,00,000 — Site A",
        subject_type="approval_request",
        subject_id="REQ-1",
        link_path="/approvals/REQ-1",
    )
    assert new_id is not None

    page = inbox(acx, headers)
    assert page["unread"] == 1
    item = page["items"][0]
    assert item["id"] == str(new_id)
    assert item["title"] == "Requisition REQ-1 needs your approval"
    assert item["body"] == "Rs 2,00,000 — Site A"
    assert item["kind"] == "action"
    assert item["source_module"] == "workflow"
    assert item["link_path"] == "/approvals/REQ-1"
    assert item["read"] is False and item["read_at"] is None


def test_mark_one_read_then_unread_filter_and_badge(acx: Acx, buyer: Buyer) -> None:
    user_id, headers = acx.member(buyer)
    first = send(buyer.org_id, user_id, title="One")
    send(buyer.org_id, user_id, title="Two")

    r = acx.client.post(f"{API}/notifications/{first}/read", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["read"] is True and r.json()["read_at"] is not None

    assert inbox(acx, headers)["unread"] == 1
    assert titles(acx, headers, unread_only=True) == ["Two"]
    # Marking again is allowed and changes nothing.
    again = acx.client.post(f"{API}/notifications/{first}/read", headers=headers)
    assert again.status_code == 200
    assert again.json()["read_at"] == r.json()["read_at"]


def test_mark_all_read(acx: Acx, buyer: Buyer) -> None:
    user_id, headers = acx.member(buyer)
    for n in range(3):
        send(buyer.org_id, user_id, title=f"Alert {n}")
    r = acx.client.post(f"{API}/notifications/read-all", headers=headers)
    assert r.status_code == 200 and r.json() == {"marked": 3}
    assert inbox(acx, headers)["unread"] == 0
    assert acx.client.post(f"{API}/notifications/read-all", headers=headers).json() == {"marked": 0}


def test_newest_first_and_paging(acx: Acx, buyer: Buyer) -> None:
    user_id, headers = acx.member(buyer)
    for n in range(5):
        send(buyer.org_id, user_id, title=f"N{n}")

    first = inbox(acx, headers, limit=2)
    assert [i["title"] for i in first["items"]] == ["N4", "N3"]
    assert first["next"] is not None

    second = inbox(acx, headers, limit=2, **first["next"])
    assert [i["title"] for i in second["items"]] == ["N2", "N1"]

    last = inbox(acx, headers, limit=2, **second["next"])
    assert [i["title"] for i in last["items"]] == ["N0"]
    assert last["next"] is None


def test_limit_is_capped_and_validated(acx: Acx, buyer: Buyer) -> None:
    _, headers = acx.member(buyer)
    assert acx.client.get(f"{API}/notifications?limit=500", headers=headers).status_code == 422
    assert acx.client.get(f"{API}/notifications?limit=0", headers=headers).status_code == 422


def test_signing_in_is_required(acx: Acx) -> None:
    # A fresh client, so no session cookie from an earlier test is sent.
    with TestClient(acx.client.app) as anonymous:
        assert anonymous.get(f"{API}/notifications").status_code == 401
        assert anonymous.post(f"{API}/notifications/read-all").status_code == 401


# -- isolation between people and between companies ------------------------------------


def test_one_person_cannot_see_or_mark_another_persons_alert(acx: Acx, buyer: Buyer) -> None:
    owner_id, owner_headers = acx.member(buyer)
    _, other_headers = acx.member(buyer)
    mine = send(buyer.org_id, owner_id, title="Only for me")

    assert "Only for me" not in titles(acx, other_headers)
    assert inbox(acx, other_headers)["unread"] == 0
    r = acx.client.post(f"{API}/notifications/{mine}/read", headers=other_headers)
    assert r.status_code == 404
    # Still unread for its owner.
    assert inbox(acx, owner_headers)["items"][0]["read"] is False


def test_one_company_cannot_see_another_companys_alerts(acx: Acx) -> None:
    a, b = acx.buyer(), acx.buyer()
    user_a, headers_a = acx.member(a)
    _, headers_b = acx.member(b)
    send(a.org_id, user_a, title="Company A only")

    assert titles(acx, headers_a) == ["Company A only"]
    assert titles(acx, headers_b) == []


def test_cannot_alert_a_user_of_another_company(acx: Acx) -> None:
    a, b = acx.buyer(), acx.buyer()
    user_b, _ = acx.member(b)
    with pytest.raises(InvalidNotification, match="not a user of this company"):
        send(a.org_id, user_b)


def test_cannot_alert_in_a_company_we_are_not_in(acx: Acx) -> None:
    a, b = acx.buyer(), acx.buyer()
    user_b, _ = acx.member(b)
    # Transaction opened for company A, alert addressed to company B.
    with tenant_session(org_id=a.org_id, org_kind=OrgKind.BUYER) as db:
        with pytest.raises(InvalidNotification, match="not the company of this transaction"):
            notif.notify(
                db,
                org_id=b.org_id,
                recipient_user_id=user_b,
                source_module="workflow",
                event_type="x.y",
                title="Cross-company",
            )


def test_database_refuses_a_row_outside_the_tenant(acx: Acx) -> None:
    """Defence in depth: even raw SQL cannot plant a row in another company."""
    a, b = acx.buyer(), acx.buyer()
    user_b, _ = acx.member(b)
    with pytest.raises(DBAPIError, match="row-level security"):
        with tenant_session(org_id=a.org_id, org_kind=OrgKind.BUYER) as db:
            db.execute(
                text(
                    "INSERT INTO notifications (id, org_id, recipient_user_id, source_module,"
                    " event_type, title) VALUES (:i, :o, :u, 'workflow', 'x.y', 'Planted')"
                ),
                {"i": uuid.uuid4(), "o": b.org_id, "u": user_b},
            )


def test_words_of_a_sent_alert_cannot_be_changed(acx: Acx, buyer: Buyer) -> None:
    """The application role may update only `read_at`."""
    user_id, _ = acx.member(buyer)
    sent = send(buyer.org_id, user_id, title="Real title")
    with pytest.raises(ProgrammingError, match="permission denied"):
        with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER, user_id=user_id) as db:
            db.execute(text("UPDATE notifications SET title = 'Faked' WHERE id = :i"), {"i": sent})
    with owner_engine().connect() as conn:
        kept = conn.execute(
            text("SELECT title FROM notifications WHERE id = :i"), {"i": sent}
        ).scalar_one()
    assert kept == "Real title"


def test_alerts_cannot_be_deleted_by_the_application(acx: Acx, buyer: Buyer) -> None:
    user_id, _ = acx.member(buyer)
    sent = send(buyer.org_id, user_id, title="Keep me")
    with pytest.raises(ProgrammingError, match="permission denied"):
        with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER, user_id=user_id) as db:
            db.execute(text("DELETE FROM notifications WHERE id = :i"), {"i": sent})


def test_vendor_user_has_their_own_inbox(acx: Acx) -> None:
    """Vendor organisations use the same inbox; a vendor sees only their own alerts."""
    org = acx.world.org(OrgKind.VENDOR)
    user_id, email = acx.user(org.id, kind=OrgKind.VENDOR)
    send(
        org.id,
        user_id,
        title="New enquiry from a buyer",
        module="vendors",
        event="vendors.enquiry",
        org_kind=OrgKind.VENDOR,
    )
    headers = acx.login(email)
    assert titles(acx, headers) == ["New enquiry from a buyer"]


# -- what the sending module must get right --------------------------------------------


def test_repeat_with_the_same_dedupe_key_stores_one_alert(acx: Acx, buyer: Buyer) -> None:
    user_id, headers = acx.member(buyer)
    first = send(buyer.org_id, user_id, title="Bill overdue", dedupe="bill-77-overdue")
    second = send(buyer.org_id, user_id, title="Bill overdue", dedupe="bill-77-overdue")
    assert first is not None and second is None
    assert titles(acx, headers).count("Bill overdue") == 1


def test_same_dedupe_key_still_reaches_each_person(acx: Acx, buyer: Buyer) -> None:
    first_user, first_headers = acx.member(buyer)
    second_user, second_headers = acx.member(buyer)
    ids = []
    with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER) as db:
        ids = notif.notify_many(
            db,
            org_id=buyer.org_id,
            recipient_user_ids=[first_user, second_user, first_user],
            source_module="workflow",
            event_type="workflow.approval_step_pending",
            title="PO-9 needs approval",
            dedupe_key="po-9",
        )
    assert len(ids) == 2  # one each; the repeated person is not alerted twice
    assert titles(acx, first_headers) == ["PO-9 needs approval"]
    assert titles(acx, second_headers) == ["PO-9 needs approval"]


def test_bad_input_from_a_sending_module_is_refused(acx: Acx, buyer: Buyer) -> None:
    user_id, _ = acx.member(buyer)
    with pytest.raises(InvalidNotification, match="title is required"):
        send(buyer.org_id, user_id, title="   ")
    with pytest.raises(InvalidNotification, match="kind must be"):
        send(buyer.org_id, user_id, kind="shouting")
    with pytest.raises(InvalidNotification, match="unknown source module"):
        send(buyer.org_id, user_id, module="not_a_module")
    with pytest.raises(InvalidNotification, match="longer than"):
        send(buyer.org_id, user_id, title="x" * 201)
    with pytest.raises(InvalidNotification, match="not a user of this company"):
        send(buyer.org_id, uuid.uuid4())


def test_there_is_no_endpoint_that_creates_an_alert(acx: Acx, buyer: Buyer) -> None:
    _, headers = acx.member(buyer)
    r = acx.client.post(
        f"{API}/notifications",
        json={"recipient_user_id": str(buyer.admin_id), "title": "Fake"},
        headers=headers,
    )
    assert r.status_code == 405
