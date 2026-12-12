"""Reminder rules (Notification Center, Rules tab): saving, validation, who may change
them, and isolation between companies.

Phase 2 stores settings only — nothing scans procurement data and nothing is sent by
e-mail, SMS or WhatsApp.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import tenant_session
from app.core.principal import OrgKind
from app.platform.notifications import public as notif
from app.platform.notifications import rules
from tests.access_harness import Acx, Buyer

API = "/api/v1"
RULES = f"{API}/notifications/rules"
SETUP = "notifications.setup"


def get_rules(acx: Acx, headers: dict[str, str]) -> dict[str, Any]:
    r = acx.client.get(RULES, headers=headers)
    assert r.status_code == 200, r.text
    return dict(r.json())


def put_rules(acx: Acx, headers: dict[str, str], body: dict[str, Any]) -> Any:
    return acx.client.put(RULES, json=body, headers=headers)


@pytest.fixture(scope="module")
def buyer(acx: Acx) -> Buyer:
    return acx.buyer()


# -- reading -----------------------------------------------------------------------------


def test_a_company_that_never_saved_gets_the_reference_defaults(acx: Acx) -> None:
    b = acx.buyer()
    body = get_rules(acx, b.admin)
    assert body["source"] == "defaults"
    assert body["events"] == dict.fromkeys(rules.EVENTS, True)
    assert body["channels"] == {"inapp": True, "email": True, "sms": True, "whatsapp": False}
    assert body["lead_days"] == {"bill": 5, "delivery": 3, "rfq": 2, "approval": 2}
    assert body["auto_scan"] is True
    assert body["updated_at"] is None and body["updated_by"] is None


def test_every_event_the_company_may_watch_is_offered(acx: Acx, buyer: Buyer) -> None:
    """The ten of the prototype, in its order, then the founder's additions."""
    r = acx.client.get(f"{RULES}/options", headers=buyer.admin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert [e["id"] for e in body["events"]] == [
        "bill_overdue",
        "bill_due",
        "rfq_deadline",
        "delivery",
        "approval",
        "po_ack",
        "bulk_expiry",
        "invoice_issue",
        "gst_risk",
        "low_stock",
        "vendor_doc_expiry",
    ]
    assert [c["id"] for c in body["channels"]] == ["inapp", "email", "sms", "whatsapp"]
    assert [lead["id"] for lead in body["lead_days"]] == ["bill", "delivery", "rfq", "approval"]


def test_only_in_app_delivers_in_this_phase(acx: Acx, buyer: Buyer) -> None:
    body = acx.client.get(f"{RULES}/options", headers=buyer.admin).json()
    delivers = {c["id"]: c["delivers"] for c in body["channels"]}
    assert delivers == {"inapp": True, "email": False, "sms": False, "whatsapp": False}
    assert body["automatic_reminders_run"] is False


def test_everybody_in_the_company_may_read_the_rules(acx: Acx, buyer: Buyer) -> None:
    _, member = acx.member(buyer)
    assert get_rules(acx, member)["source"] in ("defaults", "company")


def test_signing_in_is_required(acx: Acx) -> None:
    from fastapi.testclient import TestClient

    with TestClient(acx.client.app) as anonymous:
        assert anonymous.get(RULES).status_code == 401
        assert anonymous.put(RULES, json={"auto_scan": False}).status_code == 401


# -- saving ------------------------------------------------------------------------------


def test_saving_everything_and_reading_it_back(acx: Acx) -> None:
    b = acx.buyer()
    saved = put_rules(
        acx,
        b.admin,
        {
            "events": {"low_stock": False, "gst_risk": False},
            "channels": {"sms": False, "whatsapp": True},
            "lead_days": {"bill": 10, "approval": 0},
            "auto_scan": False,
        },
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["source"] == "company"
    assert body["events"]["low_stock"] is False and body["events"]["gst_risk"] is False
    assert body["events"]["bill_due"] is True  # untouched events stay on
    assert body["channels"] == {"inapp": True, "email": True, "sms": False, "whatsapp": True}
    assert body["lead_days"] == {"bill": 10, "delivery": 3, "rfq": 2, "approval": 0}
    assert body["auto_scan"] is False
    assert body["updated_by"] == str(b.admin_id)
    assert body["updated_at"] is not None
    # Read back through a new request: the same settings come out.
    assert get_rules(acx, b.admin) == body


def test_only_the_parts_sent_are_changed(acx: Acx) -> None:
    b = acx.buyer()
    put_rules(acx, b.admin, {"lead_days": {"rfq": 7}})
    after = put_rules(acx, b.admin, {"auto_scan": False}).json()
    assert after["lead_days"]["rfq"] == 7
    assert after["auto_scan"] is False
    assert after["channels"]["email"] is True


def test_a_change_is_recorded_in_the_history_log(acx: Acx) -> None:
    b = acx.buyer()
    assert put_rules(acx, b.admin, {"lead_days": {"delivery": 9}}).status_code == 200
    actions = [a for a, _ in acx.audit(b.org_id) if a == "notifications.rules_changed"]
    assert actions == ["notifications.rules_changed"]
    data = next(d for a, d in acx.audit(b.org_id) if a == "notifications.rules_changed")
    assert data["changed"]["lead_days"]["after"]["delivery"] == 9
    assert data["first_time"] is True


def test_the_module_interface_shows_the_saved_rules(acx: Acx) -> None:
    b = acx.buyer()
    put_rules(acx, b.admin, {"events": {"delivery": False}})
    with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER) as db:
        live = notif.reminder_rules(db, b.org_id)
    assert live["source"] == "company" and live["events"]["delivery"] is False


# -- validation --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"events": {"not_an_event": True}}, "unknown event"),
        ({"channels": {"pigeon": True}}, "unknown channel"),
        ({"lead_days": {"bill": -1}}, "between 0 and 90"),
        ({"lead_days": {"bill": 91}}, "between 0 and 90"),
        ({"lead_days": {"holiday": 3}}, "unknown lead time"),
        (
            {"channels": {"inapp": False, "email": False, "sms": False, "whatsapp": False}},
            "at least one channel",
        ),
    ],
)
def test_bad_settings_are_refused(
    acx: Acx, buyer: Buyer, body: dict[str, Any], message: str
) -> None:
    r = put_rules(acx, buyer.admin, body)
    assert r.status_code == 422, r.text
    assert message in r.text


def test_unknown_fields_and_wrong_types_are_refused(acx: Acx, buyer: Buyer) -> None:
    assert put_rules(acx, buyer.admin, {"something_else": 1}).status_code == 422
    assert put_rules(acx, buyer.admin, {"events": {"low_stock": "yes please"}}).status_code == 422
    assert put_rules(acx, buyer.admin, {"lead_days": {"bill": "ten"}}).status_code == 422


def test_a_refused_change_leaves_the_old_settings_alone(acx: Acx) -> None:
    b = acx.buyer()
    put_rules(acx, b.admin, {"lead_days": {"bill": 8}})
    assert put_rules(acx, b.admin, {"lead_days": {"bill": 999}}).status_code == 422
    assert get_rules(acx, b.admin)["lead_days"]["bill"] == 8


def test_the_database_also_refuses_an_impossible_lead_time(acx: Acx) -> None:
    """Defence in depth: the check constraint holds even against raw SQL."""
    b = acx.buyer()
    with pytest.raises(DBAPIError, match="ck_notification_rules_lead_days"):
        with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER) as db:
            db.execute(
                text("INSERT INTO notification_rules (org_id, bill_lead_days) VALUES (:o, 400)"),
                {"o": b.org_id},
            )


# -- who may change the rules ------------------------------------------------------------


def test_the_super_admin_holds_the_setup_permission(acx: Acx, buyer: Buyer) -> None:
    assert SETUP in acx.perms(buyer, buyer.admin_id)


def test_an_ordinary_member_may_not_change_the_rules(acx: Acx, buyer: Buyer) -> None:
    member_id, member = acx.member(buyer)
    assert SETUP not in acx.perms(buyer, member_id)
    assert put_rules(acx, member, {"auto_scan": False}).status_code == 403


def test_a_procurement_manager_may_not_change_the_rules(acx: Acx, buyer: Buyer) -> None:
    _, manager = acx.member(buyer, "procurement_manager")
    assert put_rules(acx, manager, {"lead_days": {"bill": 1}}).status_code == 403


def test_a_vendor_user_has_no_reminder_rules(acx: Acx) -> None:
    org = acx.world.org(OrgKind.VENDOR)
    _, email = acx.user(org.id, kind=OrgKind.VENDOR)
    headers = acx.login(email)
    assert acx.client.get(RULES, headers=headers).status_code == 403
    assert acx.client.put(RULES, json={"auto_scan": False}, headers=headers).status_code == 403


# -- isolation between companies ---------------------------------------------------------


def test_one_company_cannot_see_or_change_another_companys_rules(acx: Acx) -> None:
    a, b = acx.buyer(), acx.buyer()
    assert (
        put_rules(acx, a.admin, {"lead_days": {"bill": 11}, "auto_scan": False}).status_code == 200
    )

    # Company B still has the defaults; its own change does not touch company A.
    assert get_rules(acx, b.admin)["source"] == "defaults"
    assert put_rules(acx, b.admin, {"lead_days": {"bill": 1}}).status_code == 200
    assert get_rules(acx, a.admin)["lead_days"]["bill"] == 11
    assert get_rules(acx, b.admin)["lead_days"]["bill"] == 1


def test_the_database_refuses_rules_planted_in_another_company(acx: Acx) -> None:
    a, b = acx.buyer(), acx.buyer()
    with pytest.raises(DBAPIError, match="row-level security"):
        with tenant_session(org_id=a.org_id, org_kind=OrgKind.BUYER) as db:
            db.execute(text("INSERT INTO notification_rules (org_id) VALUES (:o)"), {"o": b.org_id})


def test_rules_of_a_company_we_are_not_in_are_invisible(acx: Acx) -> None:
    a, b = acx.buyer(), acx.buyer()
    put_rules(acx, b.admin, {"lead_days": {"bill": 12}})
    with tenant_session(org_id=a.org_id, org_kind=OrgKind.BUYER) as db:
        # Company B's row exists but is not readable here, so the defaults come back.
        assert rules.effective(db, b.org_id)["source"] == "defaults"
        visible = db.execute(text("SELECT count(*) FROM notification_rules")).scalar_one()
    assert visible == 0  # company A has saved nothing of its own


def test_event_rows_belong_to_their_company_only(acx: Acx) -> None:
    a, b = acx.buyer(), acx.buyer()
    put_rules(acx, a.admin, {"events": {"low_stock": False}})
    put_rules(acx, b.admin, {"events": {"approval": False}})
    assert get_rules(acx, a.admin)["events"]["approval"] is True
    assert get_rules(acx, b.admin)["events"]["low_stock"] is True


def test_an_unknown_event_type_cannot_reach_the_table(acx: Acx) -> None:
    b = acx.buyer()
    put_rules(acx, b.admin, {"auto_scan": True})  # make sure the parent row exists
    with pytest.raises(DBAPIError, match="ck_notification_rule_events_type"):
        with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER) as db:
            db.execute(
                text(
                    "INSERT INTO notification_rule_events (org_id, event_type, enabled)"
                    " VALUES (:o, 'made_up', true)"
                ),
                {"o": b.org_id},
            )


def test_rules_are_separate_from_the_inbox(acx: Acx, buyer: Buyer) -> None:
    """Switching an event off does not touch alerts already in the inbox (Phase 1)."""
    user_id, headers = acx.member(buyer)
    with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER) as db:
        notif.notify(
            db,
            org_id=buyer.org_id,
            recipient_user_id=user_id,
            source_module="notifications",
            event_type="low_stock",
            title="Cement is low",
        )
    put_rules(acx, buyer.admin, {"events": {"low_stock": False}})
    inbox = acx.client.get(f"{API}/notifications", headers=headers).json()
    assert [i["title"] for i in inbox["items"]] == ["Cement is low"]
