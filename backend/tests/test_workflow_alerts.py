"""Approval alerts through the Notification Center (workflow -> notifications.public)."""

from __future__ import annotations

import datetime as dt
from typing import Any
from zoneinfo import ZoneInfo

from app.core.db import tenant_session
from app.core.principal import OrgKind
from app.platform.notifications.public import ScanContext
from app.platform.workflow.alerts import _reminders, rupees
from tests.access_harness import Acx
from tests.test_workflow import LAKH, act, start, team

API = "/api/v1"
TODAY = dt.datetime.now(ZoneInfo("Asia/Kolkata")).date()


def alerts(acx: Acx, h: dict[str, str]) -> list[dict[str, Any]]:
    r = acx.client.get(f"{API}/notifications", headers=h)
    assert r.status_code == 200, r.text
    return [i for i in r.json()["items"] if i["source_module"] == "workflow"]


def titles(acx: Acx, h: dict[str, str]) -> list[str]:
    return [a["title"] for a in alerts(acx, h)]


def test_each_approver_is_alerted_when_it_is_their_turn(acx: Acx) -> None:
    t = team(acx)
    b = t["b"]
    raiser, rh = t["procurement_officer"]
    pm, af = t["procurement_manager"][1], t["accounts_finance"][1]
    req = start(b, raiser, "order", 8 * LAKH)
    rid = str(req["id"])

    mine = alerts(acx, pm)
    assert [a["title"] for a in mine] == ["Waiting for your approval"]
    assert mine[0]["kind"] == "action" and mine[0]["link_path"] == f"/approvals/{rid}"
    assert "₹8,00,000" in mine[0]["body"] and "Procurement Manager" in mine[0]["body"]
    assert titles(acx, af) == [] and titles(acx, rh) == []

    assert act(acx, pm, rid, "approve").status_code == 200
    assert titles(acx, af) == ["Waiting for your approval"]
    assert act(acx, af, rid, "approve").status_code == 200
    assert titles(acx, rh) == ["Your request was approved"]


def test_the_raiser_hears_about_questions_and_rejections(acx: Acx) -> None:
    t = team(acx)
    raiser, rh = t["procurement_officer"]
    pm = t["procurement_manager"][1]
    rid = str(start(t["b"], raiser, "order", 8 * LAKH)["id"])
    assert act(acx, pm, rid, "clarify", "Which site?").status_code == 200
    question = alerts(acx, rh)[0]
    assert question["title"] == "A question about your request" and question["kind"] == "action"
    assert '"Which site?"' in question["body"]
    assert act(acx, rh, rid, "resubmit", "Site B").status_code == 200
    # A new round alerts the first approver again.
    assert titles(acx, pm).count("Waiting for your approval") == 2
    assert act(acx, pm, rid, "reject", "Over budget").status_code == 200
    assert alerts(acx, rh)[0]["title"] == "Your request was rejected"
    assert alerts(acx, rh)[0]["kind"] == "alert"


def test_nobody_is_alerted_about_their_own_action(acx: Acx) -> None:
    t = team(acx)
    raiser, rh = t["procurement_officer"]
    rid = str(start(t["b"], raiser, "order", 8 * LAKH)["id"])
    assert act(acx, rh, rid, "withdraw", "Not needed").status_code == 200
    assert titles(acx, rh) == []


def test_the_super_admin_is_told_when_nobody_can_approve(acx: Acx) -> None:
    b = acx.buyer()
    raiser, _ = acx.member(b, "procurement_officer")
    start(b, raiser, "order", 30 * LAKH)  # first step: Procurement Manager - nobody has it
    mine = alerts(acx, b.admin)
    assert [a["title"] for a in mine] == ["Nobody can approve this step"]
    assert mine[0]["kind"] == "alert"


def test_waiting_approvals_become_reminders_after_the_lead_time(acx: Acx) -> None:
    t = team(acx)
    b = t["b"]
    raiser, _ = t["procurement_officer"]
    pm_id = t["procurement_manager"][0]
    req = start(b, raiser, "order", 8 * LAKH)

    def scan(days_later: int) -> list[Any]:
        ctx = ScanContext(
            org_id=b.org_id,
            today=TODAY + dt.timedelta(days=days_later),
            lead_days={"approval": 2},
            kinds=frozenset({"approval"}),
        )
        with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER) as db:
            return list(_reminders(db, ctx))

    assert scan(1) == []
    two = scan(2)
    assert len(two) == 1 and two[0].priority == "medium"
    assert two[0].reference == str(req["id"])
    assert [r.id for r in two[0].recipients] == [str(pm_id)]
    assert two[0].title == "Approval waiting 2 days - Test record"
    assert scan(4)[0].priority == "high"
    assert scan(4)[0].key != two[0].key  # a new reminder each day


def test_rupees_use_indian_grouping() -> None:
    assert rupees(8 * LAKH * 100) == "₹8,00,000"
    assert rupees(123456789) == "₹12,34,567.89"
    assert rupees(50000) == "₹500"
    assert rupees(2 * 100 * LAKH * 100) == "₹2,00,00,000"
