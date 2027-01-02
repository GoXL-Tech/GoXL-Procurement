"""Bulk Orders & Site Call-offs (prototype screen "bulk"): one material from one vendor at a
volume rate, assigned to sites, called off by the sites as they need it (BR-407: never more
than ordered or allocated; BR-007: a site with call-offs stays on the order)."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

from sqlalchemy import text

from app.core.db import owner_engine
from app.core.events import publish
from app.platform.relay.public import drain
from tests.access_harness import Acx, Buyer
from tests.test_service_orders import licence
from tests.vendor_helpers import Vendor, approved_relationship, register

API = "/api/v1"
BULK = f"{API}/bulk-orders"
LAKH = 100 * 100_000  # paise
LATER = (date.today() + timedelta(days=180)).isoformat()


class Desk:
    """A company with an approved vendor, a cement material on two projects (capex Rs 410.50
    a bag), and the people of the screen."""

    def __init__(self, acx: Acx, *, stores: bool = False) -> None:
        self.acx = acx
        self.b: Buyer
        self.v: Vendor
        self.b, self.v, _ = approved_relationship(acx)
        caps = ["materials.catalogue", "bulk_orders.core"]
        licence(self.b, *caps, *(["inventory.core"] if stores else []))
        self.h = self.b.admin
        self.item = self._item()
        self.p1 = self._project("Dahej Utilities")
        self.p2 = self._project("Vapi Plant")
        # Procurement works on both projects; the site engineer only on the first.
        manager_id, self.manager = acx.member(self.b, "procurement_manager")
        officer_id, self.officer = acx.member(self.b, "procurement_officer")
        for pid in (self.p1, self.p2):
            self._join(pid, manager_id, "procurement_manager")
            self._join(pid, officer_id, "procurement_officer")
        self.engineer_id, self.engineer = acx.member(self.b, "engineer_in_charge")
        self._join(self.p1, self.engineer_id, "engineer_in_charge")

    def _item(self) -> str:
        r = self.acx.client.post(
            f"{API}/materials/items",
            json={
                "item_code": f"CEM-{uuid.uuid4().hex[:4]}",
                "description": "OPC 53 cement",
                "uom": "bag",
            },
            headers=self.h,
        )
        assert r.status_code == 201, r.text
        return str(r.json()["id"])

    def _project(self, name: str) -> str:
        r = self.acx.client.post(
            f"{API}/projects",
            json={
                "code": f"EPC-{uuid.uuid4().hex[:6].upper()}",
                "name": name,
                "business_model": "epc",
                "state": "Gujarat",
            },
            headers=self.h,
        )
        assert r.status_code == 201, r.text
        pid = str(r.json()["id"])
        self.acx.client.put(
            f"{API}/projects/{pid}/departments",
            json={"departments": [{"name": "Civil", "capex_share_bp": 10000}]},
            headers=self.h,
        )
        self.acx.client.post(
            f"{API}/projects/{pid}/status", json={"status": "active"}, headers=self.h
        )
        line = self.acx.client.put(
            f"{API}/materials/projects/{pid}/items/{self.item}",
            json={"capex_rate_paise": 41_050, "approved_qty": "10000"},
            headers=self.h,
        )
        assert line.status_code in (200, 201), line.text
        return pid

    def _join(self, pid: str, uid: uuid.UUID, role: str) -> None:
        r = self.acx.client.post(
            f"{API}/projects/{pid}/team",
            json={"user_id": str(uid), "project_role": role},
            headers=self.h,
        )
        assert r.status_code == 204, r.text

    def body(self, **over: Any) -> dict[str, Any]:
        return {
            "item_id": self.item,
            "vendor_org_id": str(self.v.org_id),
            "reference_project_id": self.p1,
            "quantity": "5000",
            "rate_paise": 38_000,  # Rs 380 a bag against capex Rs 410.50
            "gst_bp": 2800,
            "freight_per_unit_paise": 500,
            "advance_bp": 1000,
            "credit_days": 45,
            "valid_till": LATER,
            "call_off_notice_days": 3,
            "min_call_off_qty": "200",
            "terms": "Delivery within 3 days of call-off",
            "allocations": [
                {"project_id": self.p1, "quantity": "3000"},
                {"project_id": self.p2, "quantity": "1500"},
            ],
            **over,
        }

    def place(self, **over: Any) -> dict[str, Any]:
        r = self.acx.client.post(BULK, json=self.body(**over), headers=self.manager)
        assert r.status_code == 201, r.text
        return dict(r.json())

    def site(self, order: dict[str, Any], pid: str) -> dict[str, Any]:
        return next(a for a in order["allocations"] if a["project_id"] == pid)

    def call_off(
        self, order: dict[str, Any], pid: str, h: dict[str, str] | None = None, **over: Any
    ) -> Any:
        body = {
            "allocation_id": self.site(order, pid)["id"],
            "quantity": "500",
            "required_by": (date.today() + timedelta(days=5)).isoformat(),
            **over,
        }
        return self.acx.client.post(
            f"{BULK}/{order['id']}/call-offs", json=body, headers=h or self.officer
        )


def test_a_bulk_order_below_the_limit_is_active_at_once_with_its_sites(acx: Acx) -> None:
    d = Desk(acx)
    o = d.place()
    # 5000 x (380 + 5) = Rs 19,25,000: below the Rs 25 lakh bulk limit of the Simple rule
    assert o["number"].startswith("BPO-") and o["status"] == "active"
    assert o["approval_request_id"] is None and o["can_call_off"]
    assert (o["item_code"].startswith("CEM-"), o["description"], o["uom"]) == (
        True,
        "OPC 53 cement",
        "bag",
    )
    assert o["commitment_paise"] == 5000 * 38_000
    assert o["value_paise"] == 5000 * 38_500
    assert o["reference_rate_paise"] == 41_050
    assert o["discount_bp"] == round((41_050 - 38_000) * 10000 / 41_050)
    assert o["saving_paise"] == 5000 * 3_050
    assert o["payment_terms"] == "10% advance, balance 45 days from invoice"
    assert (o["assigned"], o["pool"], o["balance"]) == ("4500.000", "500.000", "5000.000")
    names = {a["site_name"] for a in o["allocations"]}
    assert names == {"Dahej Utilities", "Vapi Plant"}  # no sites listed: the project itself

    elsewhere = {"project_id": str(uuid.uuid4())}
    for project, count in (({"project_id": d.p1}, 1), (elsewhere, 0)):
        found = acx.client.get(f"{BULK}/summary", params=project, headers=d.manager).json()
        assert found["active"] == count
        assert len(acx.client.get(BULK, params=project, headers=d.manager).json()) == count
    s = acx.client.get(f"{BULK}/summary", headers=d.manager).json()
    assert s == {
        "active": 1,
        "awaiting_approval": 0,
        "commitment_paise": 5000 * 38_000,
        "called_off_paise": 0,
        "called_off_pct": 0,
        "saving_paise": 5000 * 3_050,
        "total": 1,
    }


def test_placing_checks_the_vendor_material_dates_and_quantities(acx: Acx) -> None:
    d = Desk(acx)
    stranger = register(acx)
    r = acx.client.post(BULK, json=d.body(vendor_org_id=str(stranger.org_id)), headers=d.manager)
    assert r.status_code == 409  # only vendors the company has approved
    past = (date.today() - timedelta(days=1)).isoformat()
    for over in (
        {"valid_till": past},
        {"quantity": "0"},
        {"allocations": [{"project_id": d.p1, "quantity": "6000"}]},  # above the total
        {
            "allocations": [
                {"project_id": d.p1, "quantity": "10"},
                {"project_id": d.p1, "quantity": "10"},
            ]
        },  # the same site twice
    ):
        r = acx.client.post(BULK, json=d.body(**over), headers=d.manager)
        assert r.status_code == 422, (over, r.text)
    # only Procurement Manager places (prototype bulk_create)
    assert acx.client.post(BULK, json=d.body(), headers=d.officer).status_code == 403


def test_above_the_limit_it_waits_for_approval_before_any_call_off(acx: Acx) -> None:
    d = Desk(acx)
    # the company's order rule: up to Rs 25 lakh the PM, above it the CEO; the bulk limit is
    # the first band's ceiling (the prototype's DB.bulkLimit())
    rule = {
        "bands": [
            {"up_to_paise": 25 * LAKH, "steps": ["project_manager"]},
            {"up_to_paise": None, "steps": ["ceo"]},
        ]
    }
    r = acx.client.put(f"{API}/approvals/rules/order", json=rule, headers=d.h)
    assert r.status_code == 200, r.text
    o = d.place(quantity="7000", allocations=[{"project_id": d.p1, "quantity": "3000"}])
    assert o["value_paise"] > 25 * LAKH and o["status"] == "pending_approval"
    assert d.call_off(o, d.p1).status_code == 409
    assert acx.client.get(f"{BULK}/summary", headers=d.h).json()["awaiting_approval"] == 1

    ceo = acx.member(d.b, "ceo")[1]
    r = acx.client.post(f"{API}/approvals/{o['approval_request_id']}/approve", json={}, headers=ceo)
    assert r.status_code == 200, r.text
    assert acx.client.get(f"{BULK}/{o['id']}", headers=d.h).json()["status"] == "active"
    assert d.call_off(o, d.p1).status_code == 201


def test_a_call_off_stays_within_the_site_balance_minimum_and_notice(acx: Acx) -> None:
    d = Desk(acx)
    o = d.place()
    soon = (date.today() + timedelta(days=2)).isoformat()
    assert d.call_off(o, d.p1, quantity="3001").status_code == 422  # BR-407
    assert d.call_off(o, d.p1, quantity="100").status_code == 422  # below the 200 minimum
    assert d.call_off(o, d.p1, required_by=soon).status_code == 422  # 3 days' notice

    r = d.call_off(o, d.p1, quantity="2900")
    assert r.status_code == 201, r.text
    view = r.json()
    c = view["call_off"]
    assert c["number"].startswith("CO-") and c["site_name"] == "Dahej Utilities"
    assert c["value_paise"] == 2900 * 38_500 and c["gst_paise"] == round(2900 * 38_500 * 0.28)
    assert c["po_number"] is None  # issued by Purchase Orders, not made up here
    site = d.site(view, d.p1)
    assert (site["called_off"], site["balance"]) == ("2900.000", "100.000")
    assert (view["called_off"], view["balance"]) == ("2900.000", "2100.000")
    # what is left on the site is below the minimum: the whole of it may be called off
    assert d.call_off(o, d.p1, quantity="100").status_code == 201

    with owner_engine().connect() as conn:
        payload = conn.execute(
            text(
                "SELECT payload FROM outbox_events WHERE org_id = :o"
                " AND event_type = 'bulk_orders.call_off_released' ORDER BY id LIMIT 1"
            ),
            {"o": d.b.org_id},
        ).scalar_one()
    assert payload["call_off_id"] == c["id"] and payload["bulk_order_number"] == o["number"]
    assert (payload["quantity"], payload["rate_paise"], payload["gst_bp"]) == (
        "2900.000",
        38_000,
        2800,
    )
    assert payload["freight_paise"] == 2900 * 500 and payload["credit_days"] == 45
    assert payload["project_line_id"] is not None
    assert payload["terms"].startswith(f"CALL-OFF against bulk order {o['number']}")

    calls = acx.client.get(f"{BULK}/call-offs", headers=d.h).json()
    assert [x["quantity"] for x in calls] == ["100.000", "2900.000"]
    s = acx.client.get(f"{BULK}/summary", headers=d.h).json()
    assert s["called_off_paise"] == 3000 * 38_500


def test_the_purchase_order_issued_for_a_call_off_is_shown_against_it(acx: Acx) -> None:
    d = Desk(acx)
    o = d.place()
    c = d.call_off(o, d.p1).json()["call_off"]
    po_id = uuid.uuid4()
    with owner_engine().begin() as conn:
        from sqlalchemy.orm import Session

        db = Session(bind=conn)
        publish(
            db,
            org_id=d.b.org_id,
            module="purchase_orders",
            event_type="purchase_orders.po_issued",
            version=1,
            payload={
                "po_id": str(po_id),
                "number": "PO-2026-0042",
                "call_off_id": c["id"],
                "lines": [],
            },
        )
        db.flush()
    drain()
    [row] = acx.client.get(f"{BULK}/call-offs", headers=d.h).json()
    assert (row["po_id"], row["po_number"]) == (str(po_id), "PO-2026-0042")


def test_site_quantities_never_go_below_their_call_offs(acx: Acx) -> None:
    d = Desk(acx)
    o = d.place()
    assert d.call_off(o, d.p1, quantity="1000").status_code == 201
    url = f"{BULK}/{o['id']}/allocations"

    def put(*rows: tuple[str, str]) -> Any:
        body = {"allocations": [{"project_id": p, "quantity": q} for p, q in rows]}
        return acx.client.put(url, json=body, headers=d.officer)

    assert put((d.p1, "900"), (d.p2, "1500")).status_code == 422  # below the 1000 called off
    assert put((d.p2, "1500")).status_code == 422  # BR-007: a site with call-offs stays
    assert put((d.p1, "3000"), (d.p2, "2001")).status_code == 422  # above the 5000 total
    r = put((d.p1, "1000"), (d.p2, "4000"))
    assert r.status_code == 200, r.text
    v = r.json()
    assert (d.site(v, d.p1)["balance"], d.site(v, d.p2)["allocated"]) == ("0.000", "4000.000")
    assert v["pool"] == "0.000"
    # a site with no call-offs can be taken off
    assert put((d.p1, "1000")).status_code == 200


def test_closing_the_balance_stops_further_call_offs(acx: Acx) -> None:
    d = Desk(acx)
    o = d.place()
    assert d.call_off(o, d.p1, quantity="1000").status_code == 201
    close = f"{BULK}/{o['id']}/close"
    assert (
        acx.client.post(
            close, json={"reason": "Project rescheduled"}, headers=d.officer
        ).status_code
        == 403
    )
    r = acx.client.post(close, json={"reason": "Project rescheduled"}, headers=d.manager)
    assert r.status_code == 200, r.text
    v = r.json()
    assert (v["status"], v["closed_qty"], v["balance"]) == ("closed", "4000.000", "0.000")
    assert v["called_off"] == "1000.000" and v["call_offs"][0]["quantity"] == "1000.000"
    assert d.call_off(o, d.p2).status_code == 409
    assert acx.client.post(close, json={"reason": "again"}, headers=d.manager).status_code == 409
    tabs = acx.client.get(BULK, params={"tab": "active"}, headers=d.h).json()
    assert tabs == []


def test_a_site_team_sees_and_calls_off_only_its_own_projects(acx: Acx) -> None:
    d = Desk(acx)
    o = d.place()
    mine = acx.client.get(BULK, headers=d.engineer).json()
    assert [a["project_id"] for a in mine[0]["allocations"]] == [d.p1]
    assert d.call_off(o, d.p1, h=d.engineer).status_code == 201
    assert d.call_off(o, d.p2, h=d.engineer).status_code == 404
    calls = acx.client.get(f"{BULK}/call-offs", headers=d.engineer).json()
    assert {c["project_id"] for c in calls} == {d.p1}

    # an order with no allocation on their projects is not theirs to see
    other = d.place(allocations=[{"project_id": d.p2, "quantity": "100"}])
    ids = [x["id"] for x in acx.client.get(BULK, headers=d.engineer).json()]
    assert other["id"] not in ids
    assert acx.client.get(f"{BULK}/{other['id']}", headers=d.engineer).status_code == 404


def test_the_sites_and_stores_of_a_project_take_the_allocation(acx: Acx) -> None:
    d = Desk(acx, stores=True)
    made = []
    for name in ("Block A yard", "Block B yard"):
        r = acx.client.post(
            f"{API}/inventory/stores",
            json={"project_id": d.p1, "name": name, "kind": "Site store"},
            headers=d.h,
        )
        assert r.status_code == 201, r.text
        made.append(r.json()["id"])
    sites = acx.client.get(f"{BULK}/sites/{d.p1}", headers=d.manager).json()
    assert [s["site_name"] for s in sites] == ["Block A yard", "Block B yard"]
    o = d.place(
        allocations=[
            {"project_id": d.p1, "store_id": made[0], "quantity": "1000"},
            {"project_id": d.p1, "store_id": made[1], "quantity": "500"},
        ]
    )
    assert {a["site_name"] for a in o["allocations"]} == {"Block A yard", "Block B yard"}
    r = acx.client.post(
        BULK, json=d.body(allocations=[{"project_id": d.p1, "quantity": "5"}]), headers=d.manager
    )
    assert r.status_code == 422  # the project has sites: choose one
    # a project with none listed is one site, named after it
    assert acx.client.get(f"{BULK}/sites/{d.p2}", headers=d.manager).json() == [
        {"store_id": None, "site_name": "Vapi Plant", "kind": "project"}
    ]


# -- part 2: billing by site, the utilisation report, BR-007 in Inventory -------------------


def test_billing_by_site_bills_only_what_a_site_took(acx: Acx) -> None:
    d = Desk(acx)
    o = d.place()
    c = d.call_off(o, d.p1, quantity="1000").json()["call_off"]
    unit = 38_000 + 500
    taken = 1000 * unit
    taken_gst = taken + round(taken * 0.28)

    # without purchase invoices: invoiced and paid are unknown, not zero
    body = acx.client.get(f"{BULK}/billing", headers=d.h).json()
    site = next(r for r in body["rows"] if r["project_id"] == d.p1)
    assert (site["taken"], site["allocated"]) == ("1000.000", "3000.000")
    assert site["billable_paise"] == c["total_paise"] == taken_gst
    assert site["invoiced_paise"] is None and site["not_yet_invoiced_paise"] is None
    assert body["not_available"]
    left = 2000 * unit
    assert site["unbilled_balance_paise"] == left + round(left * 0.28)
    other = next(r for r in body["rows"] if r["project_id"] == d.p2)
    assert (other["taken"], other["billable_paise"]) == ("0.000", 0)

    # with purchase invoices and the PO issued, nothing invoiced yet: all of it is pending
    # purchase invoices come with the chain they sit on
    licence(
        d.b,
        "invoices.core",
        "purchase_orders.core",
        "receiving.core",
        "payables.ledger",
        "inventory.core",
        "requisitions.core",
        "rfq.core",
        "quotations.core",
    )
    with owner_engine().begin() as conn:
        from sqlalchemy.orm import Session

        db = Session(bind=conn)
        publish(
            db,
            org_id=d.b.org_id,
            module="purchase_orders",
            event_type="purchase_orders.po_issued",
            version=1,
            payload={"po_id": str(uuid.uuid4()), "number": "PO-2026-0007", "call_off_id": c["id"]},
        )
        db.flush()
    drain()
    one = acx.client.get(f"{BULK}/{o['id']}/billing", headers=d.h).json()
    site = next(r for r in one["rows"] if r["project_id"] == d.p1)
    assert one["not_available"] == []
    assert (site["invoiced_paise"], site["paid_paise"]) == (0, 0)
    assert site["not_yet_invoiced_paise"] == taken_gst

    # a site team sees only its own sites
    mine = acx.client.get(f"{BULK}/billing", headers=d.engineer).json()["rows"]
    assert {r["project_id"] for r in mine} == {d.p1}


def test_the_utilisation_report_lists_each_site_and_the_unassigned_pool(acx: Acx) -> None:
    d = Desk(acx)
    # Analytics & Reports sits on the buying chain, so a company with it has that chain too
    licence(
        d.b,
        "reporting.insights",
        "requisitions.core",
        "rfq.core",
        "quotations.core",
        "purchase_orders.core",
    )
    o = d.place()
    assert d.call_off(o, d.p1, quantity="1000").status_code == 201
    r = acx.client.get(f"{API}/reporting/reports/bulk_utilisation", headers=d.h)
    assert r.status_code == 200, r.text
    rows = {x["site"]: x for x in r.json()["rows"]}
    assert set(rows) == {"Dahej Utilities", "Vapi Plant", "(unassigned pool)"}
    dahej = rows["Dahej Utilities"]
    assert (dahej["allocated"], dahej["called_off"], dahej["balance"]) == (
        "3000.000",
        "1000.000",
        "2000.000",
    )
    assert dahej["item"] == o["item_code"]
    assert dahej["bulk_order"] == o["number"] and dahej["rate_paise"] == 38_000
    assert dahej["status"] == "Active" and dahej["discount_bp"] == o["discount_bp"]
    assert rows["(unassigned pool)"]["allocated"] == "500.000"

    one = acx.client.get(
        f"{API}/reporting/reports/bulk_utilisation", params={"project_id": d.p2}, headers=d.h
    ).json()
    assert [x["site"] for x in one["rows"]] == ["Vapi Plant"]
    csv = acx.client.get(f"{API}/reporting/reports/bulk_utilisation/export.csv", headers=d.h)
    assert csv.status_code == 200 and "Vapi Plant" in csv.text


def test_a_site_holding_bulk_quantity_cannot_be_switched_off(acx: Acx) -> None:
    d = Desk(acx, stores=True)
    made = acx.client.post(
        f"{API}/inventory/stores",
        json={"project_id": d.p1, "name": "Block A yard", "kind": "Site store"},
        headers=d.h,
    ).json()["id"]
    o = d.place(allocations=[{"project_id": d.p1, "store_id": made, "quantity": "1000"}])
    off = {"active": False}
    r = acx.client.patch(f"{API}/inventory/stores/{made}", json=off, headers=d.h)
    assert r.status_code == 409 and "BR-007" in r.text and o["number"] in r.text

    # once the balance is closed, the site may go
    closed = acx.client.post(f"{BULK}/{o['id']}/close", json={"reason": "done"}, headers=d.manager)
    assert closed.status_code == 200, closed.text
    r = acx.client.patch(f"{API}/inventory/stores/{made}", json=off, headers=d.h)
    assert r.status_code == 200, r.text
