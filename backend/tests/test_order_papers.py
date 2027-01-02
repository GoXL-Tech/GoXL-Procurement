"""What a purchase or service order carries on paper, what the company records for a vendor,
and a service requisition given straight to a contractor."""

from __future__ import annotations

import datetime as dt

import pytest

from tests.access_harness import Acx
from tests.test_packages import SOON, Bought, Together
from tests.test_service_orders import licence, service_item

TODAY = dt.date.today().isoformat()


@pytest.fixture
def bought(acx: Acx) -> Bought:
    return Bought(acx)


def test_an_order_keeps_the_terms_it_was_issued_with(bought: Bought) -> None:
    b = bought
    order = b.call("GET", "purchase-orders", ok=200)[0]
    assert order["items"][0]["description"] and order["received_pct"] in (0, None)
    assert b.call("GET", f"purchase-orders/{order['id']}/document", ok=200)["terms"] == {}
    b.call("PUT", "purchase-orders/terms", json={"warranty": "12 months", "other": "  "}, ok=200)
    assert b.call("GET", "purchase-orders/terms", ok=200) == {"warranty": "12 months"}
    paper = b.call("GET", f"purchase-orders/{order['id']}/document", ok=200)
    assert paper["terms"] == {}, "an order already sent is a contract"
    assert paper["vendor"]["name"] and paper["approved_by"]
    assert b.r.raiser is not None
    refused = b.call("PUT", "purchase-orders/terms", b.r.raiser, json={"warranty": "none"})
    assert refused.status_code == 403


def test_the_company_records_what_a_vendor_told_it(bought: Bought) -> None:
    b = bought
    order = b.call("GET", "purchase-orders", ok=200)[0]
    path = f"purchase-orders/{order['id']}/for-vendor"
    early = b.call("POST", path, json={"dispatched_on": TODAY, "vehicle": "MH12AB1234"})
    assert early.status_code == 409
    assert b.call("POST", path, b.r.raiser, json={}).status_code == 403
    now = b.call("POST", path, json={"note": "By telephone"}, ok=200)
    assert now["status"] == "acknowledged" and now["acknowledged_for_vendor"]
    assert b.call("POST", path, json={}).status_code == 409
    assert b.call("POST", path, json={"dispatched_on": TODAY}).status_code == 409
    sent = b.call("POST", path, json={"dispatched_on": TODAY, "vehicle": "MH12AB1234"}, ok=200)
    assert sent["dispatch_vehicle"] == "MH12AB1234" and sent["dispatch_for_vendor"]


def test_a_service_requisition_goes_straight_to_a_contractor(acx: Acx) -> None:
    t = Together(acx)
    for cap in ("services.catalogue", "payables.ledger", "service_orders.orders"):
        licence(t.r.buyer, cap)
    asked = t.call(
        "POST",
        "requisitions",
        t.r.raiser,
        json={
            "project_id": t.r.project_id,
            "kind": "service",
            "description": "Shuttering for the second slab",
            "uom": "sqm",
            "quantity": "100",
            "estimated_rate_paise": 40_000,
            "required_by": SOON,
        },
        ok=201,
    )
    item = service_item(acx, t.r.buyer, "SHT-1")
    order = {
        "vendor_org_id": str(t.a.org_id),
        "title": "Shuttering",
        "work_type": "labour_only",
        "requisition_id": asked["id"],
        "lines": [{"item_id": item, "qty": "100", "rate_paise": 38_000}],
    }
    assert t.call("POST", "service-orders", json=order).status_code == 409, "not approved yet"
    t.call("POST", f"requisitions/{asked['id']}/submit", t.r.raiser, ok=200)
    view = t.call("GET", f"requisitions/{asked['id']}", ok=200)
    t.q.decide(view["approval"]["id"])
    assert asked["id"] in {r["id"] for r in t.call("GET", "rfq/queue", ok=200)}

    made = t.call("POST", "service-orders", json=order, ok=201)
    assert made["project_id"] == t.r.project_id and made["source_reference"] == asked["number"]
    assert asked["id"] not in {r["id"] for r in t.call("GET", "rfq/queue", ok=200)}
    assert t.call("POST", "service-orders", json=order).status_code == 409, "only one order"
    steps = t.call("GET", f"requisitions/{asked['id']}", ok=200)["steps"]
    assert [(s["what"], s["status"]) for s in steps] == [("service_order", "draft")]
    paper = t.call("GET", f"service-orders/{made['id']}/document", ok=200)
    assert paper["vendor"]["name"] and "bills" not in paper["order"]
    listed = t.call("GET", "service-orders", ok=200)[0]
    assert listed["work_type"] == "labour_only"

    # A cancelled order gives the requisition back.
    t.call("POST", f"service-orders/{made['id']}/cancel", json={"reason": "Wrong rate"}, ok=200)
    assert asked["id"] in {r["id"] for r in t.call("GET", "rfq/queue", ok=200)}


def test_what_a_bulk_order_is_worth_is_told_while_it_is_written(acx: Acx) -> None:
    t = Together(acx)
    licence(t.r.buyer, "bulk_orders.core")
    path = f"bulk-orders/before-ordering?item_id={t.items['sand']}"
    alone = t.call("GET", path, ok=200)
    assert alone["normal_rate_paise"] is None and "approval_above_paise" in alone
    compared = t.call("GET", f"{path}&reference_project_id={t.r.project_id}", ok=200)
    assert compared["normal_rate_paise"] == 160_000
