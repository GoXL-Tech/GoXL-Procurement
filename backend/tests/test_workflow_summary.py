"""O-11: the approvals summary and "waiting for me" that the approval engine publishes."""

from __future__ import annotations

import uuid
from typing import Any

from app.core.db import tenant_session
from app.core.principal import OrgKind, Principal
from app.platform.workflow import public as wf
from tests.access_harness import Acx, Buyer
from tests.test_workflow import LAKH, act, start, team


def read(b: Buyer, user: uuid.UUID, *perms: str) -> tuple[dict[str, Any], dict[str, Any]]:
    who = Principal(user, b.org_id, OrgKind.BUYER, frozenset(perms))
    with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER, user_id=user) as db:
        return wf.approvals_summary(db, who), wf.waiting_for(db, who)


def test_summary_counts_and_values_open_approvals_and_what_waits_for_me(acx: Acx) -> None:
    t = team(acx)
    b = t["b"]
    raiser, _ = t["procurement_officer"]
    pm_id, pm = t["procurement_manager"]
    af_id, _ = t["accounts_finance"]
    order = start(b, raiser, "order", 8 * LAKH)  # Procurement Manager first
    small = start(b, raiser, "order", 2 * LAKH)
    paid = start(b, raiser, "payment", 3 * LAKH)
    done = start(b, raiser, "order", LAKH)
    while act(acx, b.admin, str(done["id"]), "approve").json()["status"] != "approved":
        pass
    assert act(acx, pm, str(small["id"]), "clarify", "Which site?").status_code == 200

    company, _ = read(b, af_id, "workflow.view_all")
    assert company["scope"] == "company"
    open_ids = {order["id"], small["id"], paid["id"]}
    assert company["open"] == len(open_ids)
    assert company["open_value_paise"] == 13 * LAKH * 100
    assert (company["pending"], company["clarification"]) == (2, 1)
    assert company["clarification_value_paise"] == 2 * LAKH * 100
    orders = company["by_ladder"]["order"]
    assert (orders["open"], orders["open_value_paise"]) == (2, 10 * LAKH * 100)
    assert (orders["waiting_for_me"], orders["waiting_on"]) == (0, {"procurement_manager": 1})
    assert company["by_ladder"]["payment"]["open"] == 1
    assert company["oldest_open_at"] is not None

    # The Procurement Manager: what waits for them, and the open requests they can see.
    summary, mine = read(b, pm_id)
    assert summary["scope"] == "mine"
    assert mine["count"] >= 1 and summary["waiting_for_me"] == mine["count"]
    assert mine["value_paise"] == summary["waiting_for_me_value_paise"]
    assert summary["open"] <= company["open"]

    # Someone with nothing to do and nothing raised sees nothing.
    nobody, _ = acx.member(b)
    summary, mine = read(b, nobody)
    assert (summary["open"], mine["count"], mine["oldest_at"]) == (0, 0, None)


def test_a_hold_is_counted_and_vendors_get_nothing(acx: Acx) -> None:
    t = team(acx)
    b = t["b"]
    raiser, _ = t["procurement_officer"]
    rid = start(b, raiser, "payment", LAKH, module="invoices")["id"]
    p = Principal(raiser, b.org_id, OrgKind.BUYER)
    with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER, user_id=raiser) as db:
        wf.set_hold(db, p, rid, owner_module="invoices", reason="GST hold")
    company, _ = read(b, raiser, "workflow.view_all")
    assert company["on_hold"] == 1
    # The raiser sees their own open request even without view_all.
    own, _ = read(b, raiser)
    assert own["open"] == 1 and own["scope"] == "mine"
    vendor = Principal(uuid.uuid4(), uuid.uuid4(), OrgKind.VENDOR)
    with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER, user_id=raiser) as db:
        assert wf.approvals_summary(db, vendor)["scope"] == "none"
        assert wf.waiting_for(db, vendor)["count"] == 0
