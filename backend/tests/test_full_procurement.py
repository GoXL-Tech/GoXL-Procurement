"""One purchase from beginning to end, through every module it passes.

project -> material -> plan -> requisition -> approval -> RFQ -> two quotes -> negotiation ->
award -> approval -> purchase order -> vendor's acknowledgement and dispatch -> challan ->
goods receipt -> stock -> invoice -> three-way match -> payment approval -> payment ->
ledger, GST, reports, dashboard and the assistant.

Everything goes through the HTTP API as the person whose work it is, and events travel by the
relay, so a break between two modules shows here even when each module's own tests pass.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

from sqlalchemy import text

from app.core.db import owner_engine
from app.core.principal import OrgKind
from app.core.registry_state import get_registry
from app.platform.relay.public import drain
from tests.access_harness import Acx
from tests.conftest import Org
from tests.test_negotiation import Negotiating
from tests.test_service_orders import API
from tests.vendor_helpers import add_account, verify_account

TODAY = dt.date.today()
CEMENT_QTY = 4000


def test_one_purchase_from_need_to_payment(acx: Acx) -> None:
    # Ready + Quoting + Negotiating: project, material, an approved requisition, a released
    # RFQ and two vendors' quotes, each through its own screen's route.
    n = Negotiating(acx)
    ready, admin, org = n.q.ready, n.admin, n.b.org_id
    acx.world.entitle(Org(org, OrgKind.BUYER), *get_registry().capabilities)

    def call(method: str, path: str, h: dict[str, str], ok: int = 200, **kw: Any) -> Any:
        r = acx.client.request(method, f"{API}/{path}", headers=h, **kw)
        assert r.status_code == ok, f"{method} {path}: {r.status_code} {r.text}"
        return r.json() if r.content else None

    def answer(question: str, h: dict[str, str] | None = None) -> dict[str, Any]:
        reply = call("POST", "assistant/ask", h or admin, json={"question_id": question})["reply"]
        assert reply["outcome"] == "answered", (question, reply["message"])
        shown = {c["key"] for c in reply["answer"]["columns"]}
        for row in reply["answer"]["rows"]:
            assert shown <= set(row), (question, shown - set(row))
        return dict(reply["answer"])

    # -- the plan and the tender rate the saving is measured against
    line = call(
        "PUT",
        f"materials/projects/{ready.project_id}/items/{ready.item_id}",
        admin,
        json={"capex_rate_paise": 41050, "tender_rate_paise": 45000, "approved_qty": "10000"},
    )
    call(
        "POST",
        f"planner/projects/{ready.project_id}/items",
        admin,
        ok=201,
        json={
            "project_line_id": line["id"],
            "quantity": "4000",
            "needed_on_site": (TODAY + dt.timedelta(days=30)).isoformat(),
            "lead_time_days": 14,
        },
    )
    plan = call("GET", f"planner/projects/{ready.project_id}", admin)
    assert plan["items"][0]["requisition_raised"] is True, "the plan sees the requisition"

    # -- negotiation: vendor B was dearer, and wins the round
    nid = n.opened()
    assert n.round(nid).status_code in (200, 201)
    assert answer("negotiations")["figures"]["going_on"] == 1
    assert n.bid(n.a, 39_500).status_code == 200
    assert n.bid(n.v_b, 38_900).status_code == 200
    done = n.post(f"/{nid}/finalise", {"vendor_org_id": str(n.v_b.org_id)}, n.pm)
    assert done.status_code == 200, done.text
    landed = done.json()["final"]["landed_rate_paise"]
    assert landed == 39_000  # Rs 389 and its share of Rs 4,000 freight

    # -- award, approval, purchase order at the negotiated rate
    n.q.order_rule()
    first = n.q.comparison().json()["quotes"]
    best = next(q for q in first if q["rank"] == 1)
    assert best["vendor_org_id"] == str(n.v_b.org_id), "the comparison uses the final rates"
    award = n.q.award(best["id"])
    assert award.status_code in (200, 201), award.text
    assert call("GET", "purchase-orders", admin) == [], "no order before the approval"
    n.q.decide(award.json()["approval_id"])
    [po] = call("GET", "purchase-orders", admin)
    detail = call("GET", f"purchase-orders/{po['id']}", admin)
    assert detail["lines"][0]["basic_rate_paise"] == 38_900
    assert po["vendor_org_id"] == str(n.v_b.org_id)

    # -- the vendor's side
    vendor = n.v_b
    call("POST", f"purchase-orders/vendor/{po['id']}/acknowledge", vendor.h)
    call(
        "POST",
        f"purchase-orders/vendor/{po['id']}/dispatch",
        vendor.h,
        json={"dispatched_on": TODAY.isoformat(), "reference": "LR-1"},
    )

    # -- goods in: the store takes them, the project manager confirms
    manager_id, manager = acx.member(n.b, "store_manager")
    incharge_id, _ = acx.member(n.b, "store_in_charge")
    store = call(
        "POST",
        "inventory/stores",
        admin,
        ok=201,
        json={
            "project_id": ready.project_id,
            "name": "Dahej main store",
            "kind": "Site store",
            "manager_user_id": str(manager_id),
            "in_charge_user_id": str(incharge_id),
        },
    )
    assert answer("expected_deliveries")["rows"][0]["pending"] == "4000.000"
    challan = call(
        "POST",
        f"receiving/orders/{po['id']}/challans",
        manager,
        ok=201,
        data={
            "challan_no": "CH-1",
            "challan_date": TODAY.isoformat(),
            "qty": str(CEMENT_QTY),
            "store_id": store["id"],
            "vehicle_no": "GJ06AB1234",
        },
        files={"file": ("challan.pdf", b"%PDF-1.4 challan", "application/pdf")},
    )
    grn = call(
        "POST",
        f"receiving/challans/{challan['id']}/grn",
        manager,
        ok=201,
        json={"qty_received": str(CEMENT_QTY)},
    )
    call("POST", f"receiving/grns/{grn['id']}/confirm", ready.approver, json={"remarks": "Checked"})
    drain()
    [held] = call("GET", "inventory/stock", admin, params={"store_id": store["id"]})
    assert held["qty"] == "4000.000"
    assert answer("expected_deliveries")["rows"] == []

    # -- the bill: three-way match, approval, payment
    accounts = acx.member(n.b, "accounts_finance")[1]
    rels = call("GET", "vendors/relationships", admin)
    rel = next(x["id"] for x in rels if str(vendor.org_id) in json.dumps(x))
    code, account = add_account(acx, vendor)
    assert code == 201, account
    assert verify_account(acx, admin, vendor, rel, account["id"]) == 200
    invoice = call(
        "POST",
        f"invoices/me/orders/{po['id']}",
        vendor.h,
        ok=201,
        json={
            "invoice_no": "INV-1",
            "invoice_date": TODAY.isoformat(),
            "lines": [{"line_ref": 1, "qty": str(CEMENT_QTY), "rate_paise": 38_900}],
        },
    )
    total = invoice["total_paise"]
    assert answer("actual_spend")["figures"]["invoices"] == 0, "not spend until it is verified"
    verified = call("POST", f"invoices/{invoice['id']}/verify", accounts, json={})
    assert verified["status"] == "verified", verified["match_issues"]
    assert answer("bills")["figures"]["unpaid_paise"] == total
    # Above Rs 5 lakh the default ladder asks for the Super Admin and then the CEO.
    ceo_id, ceo_user = acx.member(n.b, "ceo")
    payment = f"approvals/{verified['payment_request_id']}/approve"
    call("POST", payment, admin, json={})
    drain()
    assert call("GET", f"invoices/{invoice['id']}", accounts)["status"] == "verified"
    call("POST", payment, ceo_user, json={})
    drain()
    paid = call(
        "POST",
        f"invoices/{invoice['id']}/pay",
        accounts,
        json={"paid_on": TODAY.isoformat(), "mode": "neft", "utr": "UTR-1"},
    )
    assert paid["status"] == "paid"
    ledger = call("GET", f"payables/parties/{vendor.org_id}/ledger", admin)
    assert ledger["closing_balance_paise"] == 0

    # -- everyone who reads the result agrees on it
    saving = (45_000 - landed) * CEMENT_QTY
    assert answer("actual_spend")["figures"] == {
        "invoices": 1,
        "invoiced_paise": total,
        "paid_paise": total,
    }
    assert answer("bills")["rows"] == []
    assert answer("stock")["rows"][0]["qty"] == "4000.000"
    assert answer("gst")["figures"]["itc_at_risk_paise"] == invoice["gst_paise"]
    assert answer("vendor_performance")["figures"]["vendors"] == 1
    assert answer("forecast")["figures"]["last_12_months_paise"] == 0, "complete months only"
    assert answer("invoices")["rows"] == [], "nothing left to do on it"
    assert answer("to_procure")["rows"] == []
    assert answer("pending_procurement")["rows"] == []
    assert answer("late_deliveries")["rows"] == []
    figures = call("GET", "reporting/analytics", admin)["kpis"]
    assert figures["savings_vs_tender_paise"] == saving
    assert figures["live_committed_paise"] == landed * CEMENT_QTY
    assert answer("committed")["figures"]["committed_paise"] == landed * CEMENT_QTY
    # The CEO is on no project yet, so spend is named as missing and not shown as nothing.
    ceo = call("GET", "analytics/ceo-summary", ceo_user)
    assert "invoiced_paise" not in ceo["headline"]
    assert "actual_spend" in {a["id"] for a in ceo["not_available"]}
    grant = {"grant": ["projects.view_all"]}
    call("PUT", f"access/users/{ceo_id}/overrides", admin, ok=204, json=grant)
    head = call("GET", "analytics/ceo-summary", ceo_user)["headline"]
    assert (head["invoiced_paise"], head["paid_paise"]) == (total, total)
    assert head["stock_value_paise"] == held["value_paise"]
    assert head["bills_overdue"] == 0
    with owner_engine().begin() as conn:  # the requisition was raised without naming one
        conn.execute(
            text(
                "UPDATE requisitions SET department_id = (SELECT id FROM project_departments"
                " WHERE project_id = :p) WHERE id = :r"
            ),
            {"p": ready.project_id, "r": ready.requisition_id},
        )
    ceo = call("GET", "analytics/ceo-summary", admin)
    assert ceo["headline"]["achieved_saving_paise"] == saving
    assert ceo["projects"][0]["achieved_saving_paise"] == saving
    assert ceo["figures"]["negotiations"]["finalised"] == 1
    assert ceo["not_available"] == []
    assert ceo["projects"][0]["health"] == "on_track"
    assert [d["committed_paise"] for d in ceo["departments"]] == [landed * CEMENT_QTY]
    boards = {
        name: call("GET", "analytics/dashboard", admin, params={"view": name})
        for name in ("management", "procurement", "engineering", "finance")
    }
    assert boards["management"]["panels"]["spend"]["paid_paise"] == total
    assert boards["management"]["panels"]["past_purchases"][-1]["value_paise"] > 0
    assert boards["procurement"]["panels"]["savings"]["achieved_paise"] == saving
    assert boards["engineering"]["panels"]["stock"]["stock_value_paise"] == held["value_paise"]
    assert boards["procurement"]["panels"]["requisitions_awaiting_rfq"] == 0, "it has its RFQ"
    assert boards["finance"]["panels"]["payables"]["total_pending_paise"] == 0
    left = {a["id"] for board in boards.values() for a in board["not_available"]}
    assert left == {"price_distribution"}, "two quotes only: L1, L2 and L3 need three"
    desk = boards["management"]["panels"]
    assert (desk["rfq_board"]["total"], desk["orders_total"]) == (1, 1)
    assert desk["rfq_board"]["rows"][0]["stage"] == "order_released"
    assert {s["stage"]: s["count"] for s in desk["requisition_stages"]}["delivered"] == 1
    assert desk["to_receive"]["count"] == desk["late_orders"]["count"] == 0
    assert desk["by_project"][0]["received_paise"] > 0
    assert boards["finance"]["panels"]["invoice_queue"]["count"] == 0, "it is paid"
    assert str(landed * CEMENT_QTY) in json.dumps(ceo), "the CEO sees the order placed"

    # -- and it is all on the record, and none of it another company's
    trail = {action for action, _ in acx.audit(org)}
    for module in ("requisitions", "rfq", "quotations", "receiving", "invoices", "payables"):
        assert any(a.startswith(f"{module}.") for a in trail), module
    other = acx.buyer()
    acx.world.entitle(Org(other.org_id, OrgKind.BUYER), *get_registry().capabilities)
    for path in ("purchase-orders", "invoices", "requisitions", "inventory/stock"):
        assert call("GET", path, other.admin) == [], path
    assert acx.client.get(f"{API}/invoices/{invoice['id']}", headers=other.admin).status_code == 404
