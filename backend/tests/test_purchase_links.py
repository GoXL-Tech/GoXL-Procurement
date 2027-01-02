"""The links between the modules a purchase passes through, each proven end to end.

A purchase crosses requisitions, RFQ, quotations, orders, Material Master, receiving,
invoices and the vendor's portal. Every one of those is tested by itself; these tests are
about what one must tell the next, with every module of the suite licensed.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from app.core.principal import OrgKind
from app.core.registry_state import get_registry
from app.platform.relay.public import drain
from tests.access_harness import Acx
from tests.conftest import Org
from tests.test_bulk_orders import Desk
from tests.test_purchase_orders import Ordered
from tests.test_quotations import DEADLINE, Quoting
from tests.test_rfq import SOON

API = "/api/v1"
TODAY = dt.date.today()


class Company:
    """One buying company with every module, and short ways to use it."""

    def __init__(self, acx: Acx, org_id: Any, h: dict[str, str]) -> None:
        self.acx, self.org_id, self.h = acx, org_id, h
        acx.world.entitle(Org(org_id, OrgKind.BUYER), *get_registry().capabilities)

    def call(
        self, method: str, path: str, h: dict[str, str] | None = None, *, ok: int = 0, **kw: Any
    ) -> Any:
        r = self.acx.client.request(method, f"{API}/{path}", headers=h or self.h, **kw)
        if ok:
            assert r.status_code == ok, r.text
            return r.json()
        return r

    def suspend(self, vendor_org_id: Any) -> None:
        rels = self.call("GET", "vendors/relationships", ok=200)
        rel = next(r["id"] for r in rels if r["vendor_org_id"] == str(vendor_org_id))
        r = self.call("POST", f"vendors/relationships/{rel}/suspend", json={"reason": "dispute"})
        assert r.status_code == 200, r.text

    def titles(self, h: dict[str, str] | None = None) -> list[str]:
        got = self.call("GET", "notifications", h, ok=200)
        return [n["title"] for n in (got if isinstance(got, list) else got["items"])]

    def totals(self, project_id: str, item_id: str) -> dict[str, float]:
        got = self.call(
            "GET", f"materials/projects/{project_id}/items/{item_id}/quantities", ok=200
        )
        return {k: float(v) for k, v in got["totals"].items()}


class Bought(Company):
    """A material purchase of 4,000 against an approved 10,000."""

    def __init__(self, acx: Acx, *, approve: bool = True) -> None:
        self.o = Ordered(acx, approve=approve)
        self.r, self.q = self.o.ready, self.o.q
        super().__init__(acx, self.r.buyer.org_id, self.o.h)
        drain()

    @property
    def po_id(self) -> str:
        return str(self.o.only()["id"])

    def ask(self, quantity: str) -> Any:
        body = {"project_id": self.r.project_id, "kind": "material", "item_id": self.r.item_id}
        return self.call(
            "POST",
            "requisitions",
            self.r.raiser,
            json={**body, "quantity": quantity, "required_by": SOON},
        )

    def queue(self) -> list[str]:
        return [r["id"] for r in self.call("GET", "rfq/queue", ok=200)]

    def new_rfq(self, requisition_id: str) -> Any:
        vendors = [str(self.q.vendor_a.org_id), str(self.q.vendor_b.org_id)]
        body = {"requisition_id": requisition_id, "vendor_org_ids": vendors}
        return self.call("POST", "rfq", json={**body, "quotation_deadline": DEADLINE})

    def close_rfq(self) -> None:
        r = self.call("POST", f"rfq/{self.q.rfq_id}/close", json={"reason": "done"})
        assert r.status_code == 200, r.text


class Yard:
    """The project's store and the person who receives into it."""

    def __init__(self, c: Company, buyer: Any, project_id: str) -> None:
        self.c = c
        manager_id, self.h = c.acx.member(buyer, "store_manager")
        in_charge_id, _ = c.acx.member(buyer, "store_in_charge")
        body = {"project_id": project_id, "name": "Main store", "kind": "Site store"}
        people = {"manager_user_id": str(manager_id), "in_charge_user_id": str(in_charge_id)}
        store = c.call("POST", "inventory/stores", json={**body, **people}, ok=201)
        self.store_id = store["id"]

    def challan(self, po_id: str, qty: str, no: str = "C-1") -> str:
        got = self.c.call(
            "POST",
            f"receiving/orders/{po_id}/challans",
            self.h,
            ok=201,
            data={
                "challan_no": no,
                "challan_date": TODAY.isoformat(),
                "qty": qty,
                "store_id": self.store_id,
                "vehicle_no": "GJ06AB1234",
            },
            files={"file": ("c.pdf", b"%PDF-1.4 x", "application/pdf")},
        )
        return str(got["id"])

    def grn(self, challan_id: str, qty: str, **over: Any) -> None:
        body = {"qty_received": qty, **over}
        self.c.call("POST", f"receiving/challans/{challan_id}/grn", self.h, json=body, ok=201)
        drain()


# -- what is ordered counts against what was approved -----------------------------------------


def test_an_order_uses_up_the_projects_approved_quantity(acx: Acx) -> None:
    b = Bought(acx)
    totals = b.totals(b.r.project_id, b.r.item_id)
    assert (totals["ordered"], totals["awaiting_delivery"]) == (4000, 4000)

    refused = b.ask("6001")
    assert refused.status_code == 409 and "left on this project" in refused.text
    assert b.ask("6000").status_code == 201

    prices = b.call("GET", f"materials/items/{b.r.item_id}/prices", ok=200)
    assert prices["count"] == 1 and prices["last_rate_paise"] == 40_000


def test_a_cancelled_order_gives_its_quantity_back(acx: Acx) -> None:
    b = Bought(acx)
    assert b.o.cancel(b.po_id, reason="wrong grade").status_code == 200
    totals = b.totals(b.r.project_id, b.r.item_id)
    assert (totals["cancelled"], totals["awaiting_delivery"]) == (4000, 0)
    assert b.ask("10000").status_code == 201


def _limit(b: Bought, qty: str) -> None:
    """Lower the approved quantity, as a scope change made while a purchase was under way."""
    path = f"materials/projects/{b.r.project_id}/items/{b.r.item_id}"
    r = b.call("PUT", path, json={"approved_qty": qty})
    assert r.status_code == 200, r.text


def test_no_order_is_issued_beyond_the_approved_quantity_and_the_buyer_is_told(acx: Acx) -> None:
    b = Bought(acx, approve=False)
    _limit(b, "3000")
    b.q.decide(b.o.award["approval_id"])
    drain()
    assert b.o.orders().json() == []
    assert any(t.startswith("No order was issued for RFQ") for t in b.titles())


def test_an_rfq_is_refused_when_the_quantity_has_been_ordered_since(acx: Acx) -> None:
    b = Bought(acx)
    assert b.o.cancel(b.po_id, reason="wrong grade").status_code == 200
    b.close_rfq()
    _limit(b, "3000")
    refused = b.new_rfq(b.r.requisition_id)
    assert refused.status_code == 409 and "still free" in refused.text


# -- a suspended vendor is sent nothing (founder, PO-3) ----------------------------------------


def test_a_vendor_suspended_before_the_final_approval_gets_no_order(acx: Acx) -> None:
    b = Bought(acx, approve=False)
    b.suspend(b.o.vendor.org_id)
    b.q.decide(b.o.award["approval_id"])
    drain()
    drain()  # a repeated round changes nothing
    assert b.o.orders().json() == []
    assert sum(t.startswith("No order was issued for RFQ") for t in b.titles()) == 1

    # The award no longer stands, so the next vendor can be chosen and gets the order.
    assert b.q.award(b.q.rank(1), reason="r").status_code == 409  # still the suspended one
    second = b.q.award(
        b.q.rank(2), reason="the lowest bidder is suspended", exception_reason="no one else"
    )
    assert second.status_code == 201, second.text
    b.q.decide(second.json()["approval_id"])
    drain()
    assert b.o.only()["vendor_org_id"] == str(b.q.vendor_b.org_id)


def test_a_suspended_vendor_gets_no_call_off(acx: Acx) -> None:
    d = Desk(acx)
    c = Company(acx, d.b.org_id, d.h)
    order = d.place()
    c.suspend(d.v.org_id)
    refused = d.call_off(order, d.p1)
    assert refused.status_code == 409 and "not approved" in refused.text


def test_a_vendor_suspended_just_after_the_call_off_gets_no_order(acx: Acx) -> None:
    d = Desk(acx)
    c = Company(acx, d.b.org_id, d.h)
    order = d.place()
    made = d.call_off(order, d.p1)
    assert made.status_code == 201, made.text
    c.suspend(d.v.org_id)
    drain()
    drain()
    assert c.call("GET", "purchase-orders", ok=200) == []
    after = c.call("GET", f"bulk-orders/{order['id']}", ok=200)
    assert after["called_off"] == "0.000" and after["call_offs"][0]["cancelled"] is True


# -- bulk orders keep to the approved quantity too ---------------------------------------------


def test_a_site_is_not_given_more_than_its_project_may_buy(acx: Acx) -> None:
    d = Desk(acx)
    c = Company(acx, d.b.org_id, d.h)
    sites = [{"project_id": d.p1, "quantity": "10001"}]
    body = d.body(quantity="50000", allocations=sites)
    refused = c.call("POST", "bulk-orders", d.manager, json=body)
    assert refused.status_code == 422 and "10000.000" in refused.text


def test_call_offs_count_and_a_cancelled_one_goes_back_to_the_site(acx: Acx) -> None:
    d = Desk(acx)
    c = Company(acx, d.b.org_id, d.h)
    order = d.place()
    assert d.call_off(order, d.p1, quantity="1000").status_code == 201
    drain()
    drain()
    assert c.totals(d.p1, d.item)["ordered"] == 1000

    # A second bulk order may take the 9,000 that is left on this project, and no more.
    for quantity, status in (("9001", 422), ("9000", 201)):
        sites = [{"project_id": d.p1, "quantity": quantity}]
        body = d.body(quantity="9001", allocations=sites)
        assert c.call("POST", "bulk-orders", d.manager, json=body).status_code == status

    po = c.call("GET", "purchase-orders", ok=200)[0]
    r = c.call("POST", f"purchase-orders/{po['id']}/cancel", json={"reason": "not needed"})
    assert r.status_code == 200, r.text
    drain()
    assert c.totals(d.p1, d.item)["net_ordered"] == 0
    after = c.call("GET", f"bulk-orders/{order['id']}", ok=200)
    site = next(a for a in after["allocations"] if a["project_id"] == d.p1)
    assert (after["called_off"], site["balance"]) == ("0.000", "3000.000")


# -- cancelling ----------------------------------------------------------------------------------


def test_the_vendor_is_told_that_its_order_is_cancelled(acx: Acx) -> None:
    b = Bought(acx)
    number = b.o.only()["number"]
    assert b.o.cancel(b.po_id, reason="project on hold").status_code == 200
    drain()
    told = [t for t in b.titles(b.o.vendor.h) if "is cancelled" in t]
    assert len(told) == 1 and number in told[0]


def test_an_order_cannot_be_cancelled_once_goods_have_arrived(acx: Acx) -> None:
    b = Bought(acx)
    b.call("POST", f"purchase-orders/vendor/{b.po_id}/acknowledge", b.o.vendor.h, ok=200)
    yard = Yard(b, b.r.buyer, b.r.project_id)
    challan = yard.challan(b.po_id, "1000")
    # at the gate, not yet counted
    refused = b.o.cancel(b.po_id, reason="x")
    assert refused.status_code == 409 and "already arrived" in refused.text
    yard.grn(challan, "1000")
    assert b.o.cancel(b.po_id, reason="x").status_code == 409
    line = {"line_ref": 1, "qty": "1000", "rate_paise": 40_000}
    bill = {"invoice_no": "I-1", "invoice_date": TODAY.isoformat(), "lines": [line]}
    b.call("POST", f"invoices/me/orders/{b.po_id}", b.o.vendor.h, json=bill, ok=201)


def test_an_order_whose_delivery_was_all_rejected_can_be_cancelled(acx: Acx) -> None:
    b = Bought(acx)
    yard = Yard(b, b.r.buyer, b.r.project_id)
    challan = yard.challan(b.po_id, "1000")
    yard.grn(challan, "1000", qty_rejected="1000", quality="rejected", remarks="wet")
    assert b.o.cancel(b.po_id, reason="bad material").status_code == 200


# -- the same need is bought once ------------------------------------------------------------------


def test_a_bought_requisition_does_not_come_back_when_its_rfq_is_closed(acx: Acx) -> None:
    b = Bought(acx)
    b.close_rfq()
    assert b.queue() == []
    assert b.call("GET", "rfq/counts", ok=200)["awaiting_rfq"] == 0
    refused = b.new_rfq(b.r.requisition_id)
    assert refused.status_code == 409 and "already bought" in refused.text


def test_after_a_cancelled_order_the_need_can_be_bought_again(acx: Acx) -> None:
    b = Bought(acx)
    first = b.po_id
    assert b.o.cancel(first, reason="vendor withdrew").status_code == 200

    # On the same RFQ, from the next vendor.
    again = b.q.award(
        b.q.rank(2), reason="the first vendor withdrew", exception_reason="no one else is left"
    )
    assert again.status_code == 201, again.text
    b.q.decide(again.json()["approval_id"])
    drain()
    live = [o for o in b.o.orders().json() if o["status"] == "issued"]
    assert len(live) == 1 and live[0]["id"] != first

    # Or, after that one is cancelled too, on a new RFQ - and then only there.
    assert b.o.cancel(live[0]["id"], reason="also withdrew").status_code == 200
    b.close_rfq()
    assert b.queue() == [b.r.requisition_id]
    assert b.new_rfq(b.r.requisition_id).status_code == 201


# -- service and small-store purchases reach their end ------------------------------------------


def _award(acx: Acx, kind: str, *, standards: bool = True, licensed: bool = True) -> Any:
    """A requisition of this kind, approved, quoted, awarded and approved again."""
    q = Quoting(acx)
    r = q.ready
    c = Company(acx, r.buyer.org_id, q.h)
    if not licensed:
        acx.world.switch_off(Org(r.buyer.org_id, OrgKind.BUYER), "service_orders.orders")
    if standards:
        body = {"tds_section": "194C_company", "retention_bp": 500}
        c.call("PUT", "service-orders/standards", r.buyer.admin, json=body)
    work = {"sac_code": "995415", "scope": "Labour only"} if kind == "service" else {}
    asked = c.call(
        "POST",
        "requisitions",
        r.raiser,
        ok=201,
        json={
            "project_id": r.project_id,
            "kind": kind,
            "description": "Shuttering, Block A" if kind == "service" else "Safety helmets",
            "uom": "sqm" if kind == "service" else "nos",
            "quantity": "1200",
            "estimated_rate_paise": 18_000,
            "required_by": SOON,
            **work,
        },
    )
    c.call("POST", f"requisitions/{asked['id']}/submit", r.raiser)
    approval = c.call("GET", f"requisitions/{asked['id']}", ok=200)["approval_request_id"]
    c.call("POST", f"approvals/{approval}/approve", r.approver, json={}, ok=200)
    drain()
    vendors = [str(q.vendor_a.org_id), str(q.vendor_b.org_id)]
    body = {"requisition_id": asked["id"], "vendor_org_ids": vendors}
    rfq = c.call("POST", "rfq", json={**body, "quotation_deadline": DEADLINE}, ok=201)
    c.call("POST", f"rfq/{rfq['id']}/release", json={}, ok=200)
    q.rfq_id = rfq["id"]
    q.order_rule()
    q.quote(q.vendor_a, basic_rate_paise=17_000, freight_paise=0, other_charges_paise=0)
    q.quote(q.vendor_b, basic_rate_paise=17_500, freight_paise=0, other_charges_paise=0)
    q.decide(q.award(q.rank(1)).json()["approval_id"])
    drain()
    drain()
    return c, q, rfq


def test_an_awarded_service_becomes_a_service_order_the_vendor_can_bill(acx: Acx) -> None:
    c, q, rfq = _award(acx, "service")
    assert c.call("GET", "purchase-orders", ok=200) == []
    (listed,) = c.call("GET", "service-orders", ok=200)
    order = c.call("GET", f"service-orders/{listed['id']}", ok=200)
    assert order["status"] == "released" and order["value_paise"] == 1200 * 17_000
    assert (order["tds_bp"], order["retention_bp"]) == (200, 500)
    (line,) = order["lines"]
    assert (line["service_code"], line["sac_code"]) == (rfq["number"], "995415")

    vendor = q.vendor_a.h
    assert any("New service order" in t for t in c.titles(vendor))
    assert any("Service order" in t for t in c.titles())
    r = c.call("POST", f"service-orders/me/orders/{order['id']}/acknowledge", vendor)
    assert r.status_code == 200, r.text
    bill = {"bill_date": TODAY.isoformat(), "quantities": {line["id"]: "300"}}
    r = c.call("POST", f"service-orders/me/orders/{order['id']}/ra-bills", vendor, json=bill)
    assert r.status_code == 201, r.text
    work = c.call("GET", "receiving/service-orders", ok=200)
    assert [o["order_no"] for o in work["orders"]] == [order["order_no"]]


def test_a_service_order_waits_until_the_company_has_set_its_tds(acx: Acx) -> None:
    """Founder, S1 / S2: the standard TDS and retention come before any release."""
    c, q, _ = _award(acx, "service", standards=False)
    (order,) = c.call("GET", "service-orders", ok=200)
    assert order["status"] == "approved"
    path = f"service-orders/{order['id']}"
    assert c.call("POST", f"{path}/release").status_code == 409
    body = {"tds_section": "194C_company", "retention_bp": 500}
    admin = q.ready.buyer.admin
    assert c.call("PUT", "service-orders/standards", admin, json=body).status_code == 200
    done = c.call("POST", f"{path}/release", ok=200)
    assert (done["status"], done["tds_bp"], done["retention_bp"]) == ("released", 200, 500)


def test_a_cancelled_service_order_lets_the_work_be_awarded_again(acx: Acx) -> None:
    c, q, _ = _award(acx, "service", standards=False)
    (order,) = c.call("GET", "service-orders", ok=200)
    r = c.call("POST", f"service-orders/{order['id']}/cancel", json={"reason": "wrong party"})
    assert r.status_code == 200, r.text
    drain()
    again = q.award(q.rank(2), reason="the first contractor withdrew")
    assert again.status_code == 201, again.text


def test_without_service_orders_the_buyer_is_told_that_nothing_was_issued(acx: Acx) -> None:
    c, _, rfq = _award(acx, "service", standards=False, licensed=False)
    assert f"No order was issued for {rfq['number']}" in c.titles()


def test_small_store_items_are_received_and_billed(acx: Acx) -> None:
    c, q, _ = _award(acx, "small_store")
    (po,) = c.call("GET", "purchase-orders", ok=200)
    vendor = q.vendor_a.h
    c.call("POST", f"purchase-orders/vendor/{po['id']}/acknowledge", vendor, ok=200)
    assert [d["po_id"] for d in c.call("GET", "receiving/deliveries", ok=200)] == [po["id"]]
    yard = Yard(c, q.ready.buyer, q.ready.project_id)
    yard.grn(yard.challan(po["id"], "1200"), "1200")
    line = {"line_ref": 1, "qty": "1200", "rate_paise": 17_000}
    bill = {"invoice_no": "I-1", "invoice_date": TODAY.isoformat(), "lines": [line]}
    got = c.call("POST", f"invoices/me/orders/{po['id']}", vendor, json=bill, ok=201)
    accounts = acx.member(q.ready.buyer, "accounts_finance")[1]
    checked = c.call("POST", f"invoices/{got['id']}/verify", accounts, json={}, ok=200)
    assert not checked["match_issues"], checked


@pytest.mark.parametrize("kind", ["service", "small_store"])
def test_such_a_purchase_is_not_bought_twice_either(acx: Acx, kind: str) -> None:
    c, _, rfq = _award(acx, kind)
    c.call("POST", f"rfq/{rfq['id']}/close", json={"reason": "done"}, ok=200)
    assert c.call("GET", "rfq/queue", ok=200) == []
