"""The links between modules that were missing: one module's fact reaching the next one.

1. a project's BOQ fills the Material and Service Masters
2. the comparison's market rate comes from Market Rate Intelligence
3. vendor scores decide the suggested vendors
4. released service orders count as committed
5. the reminders nobody was sending
6. an RFQ can become a bulk order
7. a finished purchase order can be closed
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind, Principal
from app.modules.capex import ports
from app.modules.service_orders import public as services
from app.platform.relay.public import drain
from tests.access_harness import Acx, Buyer
from tests.conftest import Org
from tests.test_bulk_orders import LATER, Desk
from tests.test_market_rates import OPC, load, wpi_csv
from tests.test_purchase_links import Bought, Company, Yard, _award
from tests.test_rfq import DEADLINE
from tests.vendor_helpers import act, check, invite, register

API = "/api/v1"


class Http:
    def __init__(self, acx: Acx, h: dict[str, str]) -> None:
        self.acx, self.h = acx, h

    def __call__(self, method: str, path: str, want: int = 200, /, **body: Any) -> Any:
        r = self.acx.client.request(method, f"{API}{path}", json=body or None, headers=self.h)
        assert r.status_code == want, f"{method} {path}: {r.status_code} {r.text}"
        return r.json() if r.content else None


# -- 1. the BOQ and the Masters --------------------------------------------------------------


BOQ = (
    "Description,UoM,Quantity,Rate,Item Code,Type\n"
    "OPC 53 cement,Bag,4000,410,CEM-53,Material\n"
    "OPC 53 cement (tower 2),bag,1000,460,CEM-53,Material\n"
    "TMT bar 12 mm,kg,50000,62.75,TMT-12,Material\n"
    "River sand,cum,900,1500,,Material\n"
    "Wall painting,sqm,2000,85,PNT-01,Service\n"
)


class Setup:
    """A company whose Masters hold cement and painting, setting a project up from a BOQ."""

    def __init__(self, acx: Acx) -> None:
        self.b: Buyer = acx.buyer()
        acx.world.entitle(
            Org(self.b.org_id, OrgKind.BUYER),
            "capex.setup",
            "materials.catalogue",
            "services.catalogue",
        )
        self.call = Http(acx, self.b.admin)
        self.cement = self.call(
            "POST", "/materials/items", 201, item_code="CEM-53", description="Cement", uom="bag"
        )["id"]
        self.call(
            "POST", "/services/items", 201, service_code="PNT-01", title="Painting", unit="sqm"
        )
        draft = self.call(
            "POST",
            "/capex/drafts",
            201,
            business_model="epc",
            code=f"EPC-{uuid.uuid4().hex[:6].upper()}",
            name="Dahej Utilities",
            duration_months=18,
            target_saving_bp=500,
        )["id"]
        self.call("POST", f"/capex/drafts/{draft}/boq/paste", text=BOQ)
        self.call(
            "PUT",
            f"/capex/drafts/{draft}/departments",
            departments=[{"name": "Civil", "capex_share_bp": 10_000}],
        )
        self.project = self.call("POST", f"/capex/drafts/{draft}/create", 201)["project_id"]
        drain()

    def lines(self, module: str = "materials") -> list[dict[str, Any]]:
        return list(self.call("GET", f"/{module}/projects/{self.project}/items"))

    def waiting(self, module: str = "materials") -> dict[str, dict[str, Any]]:
        rows = self.call("GET", f"/{module}/boq-proposals?project_id={self.project}")
        return {r["description"]: r for r in rows}


@pytest.fixture
def setup(acx: Acx) -> Setup:
    return Setup(acx)


def test_boq_lines_with_a_known_code_fill_the_project_by_themselves(setup: Setup) -> None:
    (cement,) = setup.lines()
    assert cement["item_id"] == setup.cement and cement["source"] == "boq"
    # 4000 at Rs 410 and 1000 at Rs 460 = 5000 at Rs 420; CAPEX is 5 % below the tender rate
    assert float(cement["approved_qty"]) == 5000
    assert cement["tender_rate_paise"] == 42_000 and cement["capex_rate_paise"] == 39_900
    (painting,) = setup.lines("services")
    assert painting["service_code"] == "PNT-01" and painting["tender_rate_paise"] == 8_500
    assert setup.waiting("services") == {}


def test_other_boq_lines_wait_for_a_person_and_nothing_is_made_up(setup: Setup) -> None:
    waiting = setup.waiting()
    assert set(waiting) == {"TMT bar 12 mm", "River sand"}
    assert "no item code" in waiting["River sand"]["reason"]
    items = setup.call("GET", "/materials/items")
    assert [i["item_code"] for i in items["items"]] == ["CEM-53"]

    bar, sand = waiting["TMT bar 12 mm"], waiting["River sand"]
    path = "/materials/boq-proposals/{}/{}"
    # cement is in bags and the bar is in kg: not the same thing
    setup.call("POST", path.format(bar["id"], "accept"), 422, item_id=setup.cement)
    done = setup.call("POST", path.format(bar["id"], "accept"), new_code="TMT-12")
    assert done["status"] == "accepted" and done["item_id"]
    setup.call("POST", path.format(sand["id"], "dismiss"))
    assert setup.waiting() == {}
    setup.call("POST", path.format(sand["id"], "accept"), 422, new_code="SAND")
    assert {x["item_code"]: float(x["approved_qty"]) for x in setup.lines()} == {
        "CEM-53": 5000,
        "TMT-12": 50_000,
    }


def test_boq_proposals_need_the_right_to_change_the_master(setup: Setup, acx: Acx) -> None:
    sand = setup.waiting()["River sand"]
    _, outsider = acx.member(setup.b, "accounts_finance")
    r = acx.client.post(
        f"{API}/materials/boq-proposals/{sand['id']}/dismiss", json=None, headers=outsider
    )
    assert r.status_code == 403


# -- 2. the market rate in the comparison ----------------------------------------------------


def test_the_comparison_uses_the_official_market_rate_when_the_material_is_linked(
    acx: Acx,
) -> None:
    b = Bought(acx, approve=False)

    def market() -> int | None:
        path = f"quotations/rfqs/{b.q.rfq_id}/comparison"
        rate = b.call("GET", path, ok=200)["references"]["market_rate_paise"]
        return int(rate) if rate is not None else None

    path = f"materials/projects/{b.r.project_id}/items/{b.r.item_id}"
    body = {"benchmark_rate_paise": 41_000, "capex_rate_paise": 41_050, "approved_qty": "10000"}
    assert b.call("PUT", path, json=body).status_code == 200
    assert market() == 41_000  # typed in the Master, not linked to the index

    assert load(acx, wpi_csv(date(2025, 6, 1), opc_step=1.0)).status_code == 200
    link = {"commodity_code": OPC, "base_month": "2024-06-01"}
    b.call("PUT", f"market-rates/links/{b.r.item_id}", json=link, ok=200)
    assert market() == round(41_000 * 129 / 117)  # moved by the official index

    acx.world.switch_off(Org(b.org_id, OrgKind.BUYER), "market_rates.intelligence")
    assert market() == 41_000


# -- 3. vendor scores in the suggestions ------------------------------------------------------


def test_the_best_scored_vendor_is_suggested_first(acx: Acx) -> None:
    b = Bought(acx)
    path = f"rfq/suggested-vendors/{b.r.requisition_id}"
    winner = str(b.o.vendor.org_id)

    def rows() -> dict[str, dict[str, Any]]:
        return {v["vendor_org_id"]: v for v in b.call("GET", path, ok=200)}

    def loser_moves(state: str) -> None:
        with owner_engine().begin() as conn:
            conn.execute(
                text("UPDATE vendor_profiles SET state = :s, vendor_type = NULL"), {"s": state}
            )

    loser_moves("Kerala")
    scored = rows()[winner]
    assert 0 < scored["performance_score"] <= 100
    assert f"performance {scored['performance_score']}/100" in scored["why"]
    others = [v for k, v in rows().items() if k != winner]
    assert all("no performance record yet" in v["why"] for v in others)
    assert all(v["performance_score"] is None for v in others)

    # Without Analytics & Reports there is no score, and none is claimed.
    acx.world.switch_off(Org(b.org_id, OrgKind.BUYER), "reporting.insights")
    assert all("performance" not in v["why"] for v in rows().values())


# -- 4. service orders are committed money ----------------------------------------------------


def test_a_released_service_order_counts_as_committed(acx: Acx) -> None:
    c, q, _ = _award(acx, "service")
    project = q.ready.project_id
    ex_gst = 1200 * 17_000
    org = Org(c.org_id, OrgKind.BUYER)
    actor = Principal(
        user_id=q.ready.buyer.admin_id,
        org_id=c.org_id,
        org_kind=OrgKind.BUYER,
        permissions=frozenset({"service_orders.view", "purchase_orders.view_all"}),
    )
    with tenant_session(org_id=org.id, org_kind=org.kind, user_id=actor.user_id) as db:
        own = services.committed(db, actor)
        assert own["total_committed_paise"] == ex_gst * 118 // 100, "its own page, with GST"
        read = ports.committed(db, actor)
        assert read is not None and read[project]["committed_paise"] == ex_gst
    # and the project report, which speaks ex-GST
    report = c.call("GET", "reporting/reports/project_wise", ok=200)
    (row,) = [r for r in report["rows"] if r["services_paise"]]
    assert row["services_paise"] == ex_gst and row["committed_paise"] == 0


# -- 5. the reminders -------------------------------------------------------------------------


def events(c: Company, kind: str) -> list[dict[str, Any]]:
    return list(c.call("GET", f"notifications/events?kind={kind}", ok=200))


def send(c: Company, kind: str) -> dict[str, Any]:
    r = c.call("POST", "notifications/events/send", json={"kinds": [kind]})
    assert r.status_code == 200, r.text
    return dict(r.json())


def age(table: str, column: str, days: int) -> None:
    with owner_engine().begin() as conn:
        conn.execute(
            text(f"UPDATE {table} SET {column} = {column} - make_interval(days => :d)"),  # noqa: S608
            {"d": days},
        )


def test_an_invited_vendor_that_has_not_quoted_is_reminded_in_its_own_portal(acx: Acx) -> None:
    b = Bought(acx, approve=False)
    with owner_engine().begin() as conn:
        conn.execute(text("UPDATE quotation_awards SET status = 'rejected', settled_at = now()"))
        conn.execute(
            text("UPDATE rfqs SET quotation_deadline = current_date + 1 WHERE org_id = :o"),
            {"o": b.org_id},
        )
        conn.execute(
            text("UPDATE quotations SET status = 'withdrawn' WHERE vendor_org_id = :v"),
            {"v": b.q.vendor_b.org_id},
        )
    (due,) = events(b, "rfq_deadline")
    assert "Reminder: quote on" in due["title"]
    send(b, "rfq_deadline")
    send(b, "rfq_deadline")  # twice in a day is once
    assert sum("Reminder: quote on" in t for t in b.titles(b.q.vendor_b.h)) == 1
    assert not any("Reminder: quote on" in t for t in b.titles(b.q.vendor_a.h))  # it quoted
    assert not any("Reminder: quote" in t for t in b.titles())  # and not in the buyer's inbox

    b.suspend(b.q.vendor_b.org_id)
    assert events(b, "rfq_deadline") == []


def test_an_order_not_acknowledged_and_a_late_delivery_are_chased(acx: Acx) -> None:
    b = Bought(acx)
    assert events(b, "po_ack") == [] and events(b, "delivery") == []
    age("purchase_orders", "issued_at", 2)
    with owner_engine().begin() as conn:
        conn.execute(text("UPDATE purchase_orders SET delivery_due = current_date - 3"))
    (ack,) = events(b, "po_ack")
    assert ack["title"].startswith("Please acknowledge")
    send(b, "po_ack")
    assert ack["title"] in b.titles(b.o.vendor.h)

    (late,) = events(b, "delivery")
    assert late["priority"] == "high" and "overdue" in late["title"]
    send(b, "delivery")
    assert late["title"] in b.titles(b.o.vendor.h) and late["title"] in b.titles(b.r.raiser)

    b.call("POST", f"purchase-orders/vendor/{b.po_id}/acknowledge", b.o.vendor.h, ok=200)
    assert events(b, "po_ack") == []
    yard = Yard(b, b.r.buyer, b.r.project_id)
    yard.grn(yard.challan(b.po_id, "4000"), "4000")
    assert events(b, "delivery") == []


def test_a_bulk_order_about_to_expire_is_flagged(acx: Acx) -> None:
    d = Desk(acx)
    c = Company(acx, d.b.org_id, d.h)
    d.place()
    assert events(c, "bulk_expiry") == []
    with owner_engine().begin() as conn:
        conn.execute(text("UPDATE bulk_orders SET valid_till = current_date + 20"))
    (due,) = events(c, "bulk_expiry")
    assert "5000 bag" in due["message"]
    send(c, "bulk_expiry")
    assert due["title"] in c.titles(d.manager)


def test_a_mismatched_invoice_tells_accounts_why_and_the_vendor_only_that(acx: Acx) -> None:
    b = Bought(acx)
    b.call("POST", f"purchase-orders/vendor/{b.po_id}/acknowledge", b.o.vendor.h, ok=200)
    yard = Yard(b, b.r.buyer, b.r.project_id)
    yard.grn(yard.challan(b.po_id, "4000"), "4000")
    line = {"line_ref": 1, "qty": "4000", "rate_paise": 60_000}
    bill = {"invoice_no": "I-9", "invoice_date": date.today().isoformat(), "lines": [line]}
    got = b.call("POST", f"invoices/me/orders/{b.po_id}", b.o.vendor.h, json=bill, ok=201)
    accounts = acx.member(b.r.buyer, "accounts_finance")[1]
    assert (
        b.call("POST", f"invoices/{got['id']}/verify", accounts, json={}, ok=200)["status"]
        == "mismatch"
    )
    found = {e["title"]: e["message"] for e in events(b, "invoice_issue")}
    assert set(found) == {"Invoice mismatch - I-9", "Your invoice I-9 needs attention"}
    assert "%" not in found["Your invoice I-9 needs attention"]  # nothing of our tolerance
    send(b, "invoice_issue")
    assert "Invoice mismatch - I-9" in b.titles(accounts)
    mine = b.titles(b.o.vendor.h)
    assert "Your invoice I-9 needs attention" in mine and "Invoice mismatch - I-9" not in mine


# -- 6. an RFQ becomes a bulk order -----------------------------------------------------------


class BulkRfq:
    def __init__(self, acx: Acx) -> None:
        self.d = Desk(acx)
        self.c = Company(acx, self.d.b.org_id, self.d.h)
        second = register(acx)
        rel = invite(acx, self.d.b, second)["id"]
        act(acx, second.h, f"vendors/me/relationships/{rel}/accept")
        check(acx, self.d.h, self.d.b, second, rel)
        act(acx, self.d.h, f"vendors/relationships/{rel}/approve")
        self.vendors = [self.d.v, second]
        rule = {"bands": [{"up_to_paise": None, "steps": ["project_manager"]}]}
        self.c.call("PUT", "approvals/rules/order", json=rule, ok=200)
        uid, self.approver = acx.member(self.d.b, "project_manager")
        self.d._join(self.d.p1, uid, "project_manager")

    def make(self, **over: Any) -> Any:
        body = {
            "project_id": self.d.p1,
            "item_id": self.d.item,
            "quantity": "5000",
            "valid_till": LATER,
            "call_off_notice_days": 3,
            "min_call_off_qty": "200",
            "allocations": [
                {"project_id": self.d.p1, "quantity": "3000"},
                {"project_id": self.d.p2, "quantity": "1500"},
            ],
            "vendor_org_ids": [str(v.org_id) for v in self.vendors],
            "quotation_deadline": DEADLINE,
            **over,
        }
        return self.c.call("POST", "rfq/bulk", json=body)

    def approved(self) -> dict[str, Any]:
        made = self.make()
        assert made.status_code == 201, made.text
        rfq = dict(made.json())
        self.c.call("POST", f"rfq/{rfq['id']}/release", json={}, ok=200)
        for vendor, rate in zip(self.vendors, (38_000, 39_000), strict=True):
            quote = {
                "basic_rate_paise": rate,
                "gst_bp": 2800,
                "freight_paise": 2_500_000,
                "delivery_days": 5,
                "validity_days": 60,
                "credit_days": 45,
                "technical_compliance": "compliant",
            }
            r = self.c.call("POST", f"quotations/rfqs/{rfq['id']}/quote", vendor.h, json=quote)
            assert r.status_code == 201, r.text
        statement = self.c.call("GET", f"quotations/rfqs/{rfq['id']}/comparison", ok=200)
        assert statement["references"]["capex_rate_paise"] == 41_050
        l1 = next(q["id"] for q in statement["quotes"] if q["rank"] == 1)
        award = self.c.call("POST", f"quotations/rfqs/{rfq['id']}/award", json={"quotation_id": l1})
        assert award.status_code == 201, award.text
        self.approval = award.json()["approval_id"]
        return rfq

    def decide(self) -> None:
        self.c.call("POST", f"approvals/{self.approval}/approve", self.approver, json={}, ok=200)
        for _ in range(3):
            drain()


def test_an_awarded_bulk_rfq_becomes_a_bulk_order_the_sites_can_call_off(acx: Acx) -> None:
    b = BulkRfq(acx)
    rfq = b.approved()
    assert rfq["requisition_id"] is None and rfq["bulk"]["valid_till"] == LATER
    assert "Bulk rate contract" in rfq["commercial_terms"]
    assert "Vapi" not in rfq["commercial_terms"]  # the vendors are not told our sites
    b.decide()
    assert b.c.call("GET", "purchase-orders", ok=200) == []
    (order,) = b.c.call("GET", "bulk-orders", ok=200)
    assert (order["status"], order["rfq_number"]) == ("active", rfq["number"])
    assert order["vendor_org_id"] == str(b.vendors[0].org_id)
    assert (order["rate_paise"], order["freight_per_unit_paise"]) == (38_000, 500)
    assert order["reference_rate_paise"] == 41_050 and order["min_call_off_qty"] == "200.000"
    assert {a["allocated"] for a in order["allocations"]} == {"3000.000", "1500.000"}
    assert any(t.startswith("Bulk order BPO-") for t in b.c.titles())

    assert b.d.call_off(order, b.d.p1).status_code == 201
    drain()
    drain()
    (po,) = b.c.call("GET", "purchase-orders", ok=200)
    assert po["basic_value_paise"] == 500 * 38_000
    b.c.call("GET", "reporting/reports/analytics")
    assert b.c.call("GET", "rfq/queue", ok=200) == []


def test_a_bulk_rfq_keeps_the_bulk_order_rules(acx: Acx) -> None:
    b = BulkRfq(acx)
    over = b.make(allocations=[{"project_id": b.d.p1, "quantity": "5001"}])
    assert over.status_code == 409 and "exceed" in over.text
    beyond = b.make(quantity="20000", allocations=[{"project_id": b.d.p1, "quantity": "10001"}])
    assert beyond.status_code == 409 and "approved quantity" in beyond.text
    assert b.make(valid_till=date.today().isoformat()).status_code == 409
    assert b.make(vendor_org_ids=[str(b.vendors[0].org_id)]).status_code == 422
    acx.world.switch_off(Org(b.c.org_id, OrgKind.BUYER), "bulk_orders.core")
    refused = b.make()
    assert refused.status_code == 409 and "Bulk Orders" in refused.text


def test_a_bulk_award_that_can_no_longer_stand_is_told_and_undone(acx: Acx) -> None:
    b = BulkRfq(acx)
    rfq = b.approved()
    past = (date.today() - timedelta(days=1)).isoformat()
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE rfqs SET bulk_spec = jsonb_set(bulk_spec, '{valid_till}', to_jsonb(:d))"
                " WHERE id = CAST(:r AS uuid)"
            ).bindparams(d=past, r=rfq["id"])
        )
    b.decide()
    assert b.c.call("GET", "bulk-orders", ok=200) == []
    assert f"No order was issued for {rfq['number']}" in b.c.titles()


def test_a_site_whose_quantity_is_gone_is_left_for_a_person_to_assign(acx: Acx) -> None:
    b = BulkRfq(acx)
    b.approved()
    path = f"materials/projects/{b.d.p2}/items/{b.d.item}"
    r = b.c.call("PUT", path, json={"capex_rate_paise": 41_050, "approved_qty": "1000"})
    assert r.status_code == 200, r.text
    b.decide()
    (order,) = b.c.call("GET", "bulk-orders", ok=200)
    assert [a["allocated"] for a in order["allocations"]] == ["3000.000"]
    assert order["pool"] == "2000.000"


# -- 7. closing a finished order --------------------------------------------------------------


def business(b: Company, model: str) -> None:
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO organisation_settings (org_id, business_model) VALUES (:o, :m)"
                " ON CONFLICT (org_id) DO UPDATE SET business_model = :m"
            ),
            {"m": model, "o": b.org_id},
        )


def test_an_order_is_closed_when_everything_has_arrived_by_the_right_head(acx: Acx) -> None:
    b = Bought(acx)
    business(b, "epc")
    manager = b.r.approver  # the project's Project Manager
    uid, procurement = acx.member(b.r.buyer, "procurement_manager")
    body = {"user_id": str(uid), "project_role": "procurement_manager"}
    assert b.call("POST", f"projects/{b.r.project_id}/team", json=body).status_code == 204

    def close(h: dict[str, str], **body: Any) -> Any:
        return b.call("POST", f"purchase-orders/{b.po_id}/close", h, json=body)

    b.call("POST", f"purchase-orders/vendor/{b.po_id}/acknowledge", b.o.vendor.h, ok=200)
    yard = Yard(b, b.r.buyer, b.r.project_id)
    yard.grn(yard.challan(b.po_id, "1000"), "1000")
    short = close(manager)
    assert short.status_code == 409 and "everything" in short.text
    yard.grn(yard.challan(b.po_id, "3000", "C-2"), "3000")

    wrong = close(procurement)
    assert wrong.status_code == 403
    business(b, "manufacturer")
    assert close(manager).status_code == 403
    done = close(procurement)
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "closed" and done.json()["closed_by"] == str(uid)
    assert close(procurement).status_code == 409
    assert b.o.cancel(b.po_id, reason="x").status_code == 409

    # Still committed, still received, and the vendor can still bill it.
    assert b.totals(b.r.project_id, b.r.item_id)["received"] == 4000
    line = {"line_ref": 1, "qty": "4000", "rate_paise": 40_000}
    bill = {"invoice_no": "I-1", "invoice_date": date.today().isoformat(), "lines": [line]}
    b.call("POST", f"invoices/me/orders/{b.po_id}", b.o.vendor.h, json=bill, ok=201)


def test_without_receive_material_closing_needs_a_reason(acx: Acx) -> None:
    b = Bought(acx)
    acx.world.switch_off(Org(b.org_id, OrgKind.BUYER), "receiving.core")
    path = f"purchase-orders/{b.po_id}/close"
    assert b.call("POST", path, json={}).status_code == 409
    done = b.call("POST", path, json={"reason": "all 4000 bags counted at site"}, ok=200)
    assert done["close_reason"] == "all 4000 bags counted at site"
