"""Vendor Portal (screen 14): the vendor's RFQ inbox, its notices and dashboard boxes.

Real vendors, a real RFQ from Ayush's module, the real relay. The rules pinned here are the
ones the vendor must never see broken (traceability R-103, R-104, R-205): only RFQs
released to it, only from a company that approves it, each labelled with its company.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.core.db import owner_engine
from app.platform.relay.public import drain
from tests.access_harness import Acx
from tests.test_rfq import API, Ready
from tests.vendor_helpers import act, check, invite, register

PORTAL = f"{API}/portal"


@pytest.fixture
def ready(acx: Acx) -> Ready:
    return Ready(acx)


def released(ready: Ready) -> dict[str, Any]:
    rfq = ready.create(commercial_terms="Ex-works Dahej, 30 days credit").json()
    r = ready.acx.client.post(f"{API}/rfq/{rfq['id']}/release", json={}, headers=ready.h)
    assert r.status_code == 200, r.text
    drain()
    return dict(r.json())


def inbox(acx: Acx, h: dict[str, str], **params: Any) -> list[dict[str, Any]]:
    r = acx.client.get(f"{PORTAL}/rfqs", params=params, headers=h)
    assert r.status_code == 200, r.text
    return list(r.json())


def alerts(acx: Acx, h: dict[str, str]) -> list[dict[str, Any]]:
    items = acx.client.get(f"{API}/notifications", headers=h).json()["items"]
    return [i for i in items if i["source_module"] == "vendor_portal"]


def relationship(ready: Ready) -> str:
    with owner_engine().connect() as conn:
        return str(
            conn.execute(
                text(
                    "SELECT id FROM buyer_vendor_relationships"
                    " WHERE org_id = :b AND vendor_org_id = :v"
                ),
                {"b": ready.buyer.org_id, "v": ready.vendor.org_id},
            ).scalar()
        )


def test_the_vendor_sees_an_rfq_only_once_it_is_released(ready: Ready) -> None:
    acx, v = ready.acx, ready.vendor
    rfq = ready.create().json()
    assert inbox(acx, v.h) == []  # a draft reaches nobody
    ready.acx.client.post(f"{API}/rfq/{rfq['id']}/submit", json=None, headers=ready.h)
    assert inbox(acx, v.h) == []  # nor one pending release
    assert acx.client.get(f"{PORTAL}/rfqs/{rfq['id']}", headers=v.h).status_code == 404

    ready.acx.client.post(f"{API}/rfq/{rfq['id']}/release", json={}, headers=ready.h)
    [row] = inbox(acx, v.h)
    assert (row["number"], row["status"], row["accepting_quotes"]) == (rfq["number"], "open", True)
    assert (row["description"], row["quantity"], row["uom"]) == ("OPC 53 cement", "4000.000", "bag")
    assert row["company_org_id"] == str(ready.buyer.org_id) and row["company_name"]
    assert row["days_left"] == 10 and row["deadline_passed"] is False
    assert row["my_quotation"] is None and row["can_quote"] is True  # not submitted yet
    assert "vendors" not in row  # never who else was invited
    detail = acx.client.get(f"{PORTAL}/rfqs/{rfq['id']}", headers=v.h)
    assert detail.status_code == 200 and detail.json()["id"] == rfq["id"]


def test_the_vendors_team_is_told_once_and_the_dashboard_counts_it(ready: Ready) -> None:
    acx, v = ready.acx, ready.vendor
    rfq = released(ready)
    [notice] = alerts(acx, v.h)
    assert notice["title"].startswith(f"New RFQ {rfq['number']} from ")
    assert (notice["kind"], notice["link_path"]) == ("action", f"/portal/rfqs/{rfq['id']}")
    assert "OPC 53 cement" in notice["body"] and "Quote by" in notice["body"]
    drain()
    assert len(alerts(acx, v.h)) == 1  # a second delivery alerts nobody twice

    d = acx.client.get(f"{PORTAL}/dashboard", headers=v.h).json()
    assert (d["new_rfq_invitations"], d["open_rfqs"], d["closing_soon"]) == (1, 1, 0)
    assert d["quotations_submitted"] == 0
    [action] = d["action_required"]
    assert (action["kind"], action["rfq_id"]) == ("rfq_new", rfq["id"])

    # The buyer chases: the inbox and the action list say so.
    acx.client.post(f"{API}/rfq/{rfq['id']}/remind", json=None, headers=ready.h)
    assert inbox(acx, v.h)[0]["reminded_at"] is not None
    d = acx.client.get(f"{PORTAL}/dashboard", headers=v.h).json()
    assert d["action_required"][0]["title"] == f"Reminder {rfq['number']}"


def test_closing_and_a_passed_deadline(ready: Ready) -> None:
    acx, v = ready.acx, ready.vendor
    rfq = released(ready)
    with owner_engine().begin() as conn:
        conn.execute(
            text("UPDATE rfqs SET quotation_deadline = :d WHERE id = :r"),
            {"d": date.today() - timedelta(days=1), "r": rfq["id"]},
        )
    [row] = inbox(acx, v.h)
    assert (row["deadline_passed"], row["accepting_quotes"], row["days_left"]) == (
        True,
        False,
        None,
    )
    assert inbox(acx, v.h, status="open") == [] and len(inbox(acx, v.h, status="closed")) == 1

    acx.client.post(
        f"{API}/rfq/{rfq['id']}/close", json={"reason": "Enough quotes"}, headers=ready.h
    )
    drain()
    [row] = inbox(acx, v.h)
    assert row["status"] == "closed" and row["closed_at"] is not None
    assert [a["event_type"] for a in alerts(acx, v.h)] == ["rfq_closed", "rfq_invitation"]
    assert acx.client.get(f"{PORTAL}/dashboard", headers=v.h).json()["open_rfqs"] == 0


def test_a_cancelled_rfq_that_never_went_out_tells_nobody(ready: Ready) -> None:
    rfq = ready.create().json()
    ready.acx.client.post(f"{API}/rfq/{rfq['id']}/close", json={}, headers=ready.h)
    drain()
    assert alerts(ready.acx, ready.vendor.h) == []


def test_a_suspended_vendor_sees_none_of_that_companys_rfqs(ready: Ready) -> None:
    acx, v = ready.acx, ready.vendor
    rfq = released(ready)
    r = acx.client.post(
        f"{API}/vendors/relationships/{relationship(ready)}/suspend",
        json={"reason": "Quality complaints"},
        headers=ready.h,
    )
    assert r.status_code == 200, r.text
    assert inbox(acx, v.h) == []
    assert acx.client.get(f"{PORTAL}/rfqs/{rfq['id']}", headers=v.h).status_code == 404
    assert acx.client.get(f"{PORTAL}/dashboard", headers=v.h).json()["open_rfqs"] == 0


def test_strangers_and_buyers_see_nothing(ready: Ready) -> None:
    acx = ready.acx
    rfq = released(ready)
    stranger = register(acx)  # a vendor never invited to this RFQ
    assert inbox(acx, stranger.h) == []
    assert acx.client.get(f"{PORTAL}/rfqs/{rfq['id']}", headers=stranger.h).status_code == 404
    assert alerts(acx, stranger.h) == []
    assert acx.client.get(f"{PORTAL}/rfqs", headers=ready.h).status_code == 403  # a buyer
    unknown = acx.client.get(f"{PORTAL}/rfqs/{uuid.uuid4()}", headers=ready.vendor.h)
    assert unknown.status_code == 404


def test_a_vendor_of_two_companies_sees_each_labelled_and_separate(ready: Ready) -> None:
    acx, v = ready.acx, ready.vendor
    first = released(ready)
    other = Ready(acx)  # a second company, with its own approved vendor
    rel = invite(acx, other.buyer, v)["id"]
    act(acx, v.h, f"vendors/me/relationships/{rel}/accept")
    check(acx, other.h, other.buyer, v, rel)
    act(acx, other.h, f"vendors/relationships/{rel}/approve")
    second = other.create(vendor_org_ids=[str(v.org_id), str(other.vendor.org_id)]).json()
    acx.client.post(f"{API}/rfq/{second['id']}/release", json={}, headers=other.h)
    drain()

    rows = {r["id"]: r for r in inbox(acx, v.h)}
    assert set(rows) == {first["id"], second["id"]}
    assert rows[first["id"]]["company_org_id"] == str(ready.buyer.org_id)
    assert rows[second["id"]]["company_org_id"] == str(other.buyer.org_id)
    only = inbox(acx, v.h, company=str(other.buyer.org_id))
    assert [r["id"] for r in only] == [second["id"]]
    assert acx.client.get(f"{PORTAL}/dashboard", headers=v.h).json()["companies"] == 2
    assert len(alerts(acx, v.h)) == 2
    # The other company's own vendor sees only the RFQ it was sent.
    assert [r["id"] for r in inbox(acx, other.vendor.h)] == [second["id"]]


# -- quotations (contract X2 with Ayush's quotations module) -------------------------------

QUOTE: dict[str, Any] = {
    "basic_rate_paise": 40000,
    "gst_bp": 1800,
    "freight_paise": 2_00_000_00,
    "other_charges_paise": 0,
    "delivery_days": 15,
    "validity_days": 30,
    "advance_bp": 1000,
    "credit_days": 30,
    "technical_compliance": "compliant",
    "make_brand": "UltraTech",
}


def quote(ready: Ready, rfq_id: str) -> dict[str, Any]:
    r = ready.acx.client.post(
        f"{API}/quotations/rfqs/{rfq_id}/quote", json=QUOTE, headers=ready.vendor.h
    )
    assert r.status_code == 201, r.text
    return dict(r.json())


def test_a_submitted_quote_shows_in_the_inbox_and_the_dashboard(ready: Ready) -> None:
    acx, v = ready.acx, ready.vendor
    rfq = released(ready)
    q = quote(ready, rfq["id"])
    [row] = inbox(acx, v.h)
    mine = row["my_quotation"]
    assert (mine["id"], mine["status"], mine["basic_rate_paise"]) == (q["id"], "submitted", 40000)
    assert row["can_quote"] is False  # sealed once placed (BR-304)
    d = acx.client.get(f"{PORTAL}/dashboard", headers=v.h).json()
    # Prototype: "New RFQ invitations" are open RFQs not yet quoted.
    assert (d["new_rfq_invitations"], d["open_rfqs"], d["quotations_submitted"]) == (0, 1, 1)
    assert d["action_required"] == []


def test_the_vendors_quotations_and_the_quotation_document(ready: Ready) -> None:
    acx, v = ready.acx, ready.vendor
    rfq = released(ready)
    q = quote(ready, rfq["id"])
    [row] = acx.client.get(f"{PORTAL}/quotations", headers=v.h).json()
    assert (row["id"], row["rfq_number"], row["description"]) == (
        q["id"],
        rfq["number"],
        "OPC 53 cement",
    )
    assert row["company_name"] and row["quantity"] == "4000.000"
    doc = acx.client.get(f"{PORTAL}/quotations/{q['id']}/document", headers=v.h)
    assert doc.status_code == 200, doc.text
    d = doc.json()
    assert d["from"]["gstin"] and d["from"]["name"]
    assert d["reference"] == rfq["number"] and d["subject"].startswith("Offer against RFQ")
    # 4000 bags x Rs 400 + Rs 2,00,000 freight, GST 18 % on the landed value.
    assert d["line"]["amount_paise"] == 4000 * 40000
    landed = 4000 * 40000 + 2_00_000_00
    assert (d["gst_amount_paise"], d["total_paise"]) == (landed * 18 // 100, landed * 118 // 100)
    assert d["payment_terms"] == "10% advance, balance 30 days from invoice"
    assert d["delivery"] == "15 days from PO date" and d["line"]["make_brand"] == "UltraTech"
    # Another vendor, a buyer, or an unknown id: nothing.
    stranger = register(acx)
    other = acx.client.get(f"{PORTAL}/quotations/{q['id']}/document", headers=stranger.h)
    assert other.status_code == 404
    assert acx.client.get(f"{PORTAL}/quotations", headers=ready.h).status_code == 403
    assert acx.client.get(f"{PORTAL}/quotations", headers=stranger.h).json() == []


def test_a_suspended_vendors_quotes_leave_the_portal_with_the_company(ready: Ready) -> None:
    acx, v = ready.acx, ready.vendor
    rfq = released(ready)
    quote(ready, rfq["id"])
    code, _ = act(acx, ready.h, f"vendors/relationships/{relationship(ready)}/suspend", reason="x")
    assert code == 200
    assert acx.client.get(f"{PORTAL}/quotations", headers=v.h).json() == []
    assert acx.client.get(f"{PORTAL}/dashboard", headers=v.h).json()["quotations_submitted"] == 0


# -- purchase orders (contracts X3, X4 with Ayush's purchase_orders) ------------------------


def portal_orders(o: Any, vendor: Any | None = None, **params: Any) -> list[dict[str, Any]]:
    r = o.acx.client.get(f"{PORTAL}/purchase-orders", params=params, headers=(vendor or o.vendor).h)
    assert r.status_code == 200, r.text
    return list(r.json())


def test_the_purchase_orders_tab_and_the_dashboard(acx: Acx) -> None:
    from tests.test_purchase_orders import Ordered

    o = Ordered(acx)
    drain()
    [row] = portal_orders(o)
    assert row["company_org_id"] == str(o.ready.buyer.org_id) and row["company_name"]
    assert (row["description"], row["quantity"], row["uom"]) == ("OPC 53 cement", "4000.000", "bag")
    assert row["payment_terms"] == "45 days from invoice"
    assert row["received_quantity"] is None  # goods receipt is not built: unknown, not 0
    assert (row["status"], row["can_acknowledge"], row["can_dispatch"]) == ("issued", True, False)
    d = acx.client.get(f"{PORTAL}/dashboard", headers=o.vendor.h).json()
    assert (d["awarded_pos"], d["awarded_value_paise"], d["deliveries_scheduled"]) == (
        1,
        row["total_paise"],
        1,
    )
    [ack] = [a for a in d["action_required"] if a["kind"] == "po_acknowledge"]
    assert ack["title"] == f"Acknowledge {row['number']}" and ack["po_id"] == row["id"]

    # The vendor's team is told once that the order is waiting for them.
    [notice] = [a for a in alerts(acx, o.vendor.h) if a["event_type"] == "po_issued"]
    assert notice["title"] == f"New purchase order {row['number']} from {row['company_name']}"
    assert notice["link_path"] == f"/portal/purchase-orders/{row['id']}"
    drain()
    assert len([a for a in alerts(acx, o.vendor.h) if a["event_type"] == "po_issued"]) == 1

    # Acknowledge (Purchase Orders' route), then "Mark dispatched" becomes possible.
    assert o.acknowledge(row["id"]).status_code == 200
    row = acx.client.get(f"{PORTAL}/purchase-orders/{row['id']}", headers=o.vendor.h).json()
    assert (row["status"], row["can_acknowledge"], row["can_dispatch"]) == (
        "acknowledged",
        False,
        True,
    )
    d = acx.client.get(f"{PORTAL}/dashboard", headers=o.vendor.h).json()
    assert not [a for a in d["action_required"] if a["kind"] == "po_acknowledge"]
    assert o.dispatch(row["id"]).status_code == 200
    [row] = portal_orders(o, status="open")
    assert (row["dispatch_reference"], row["can_dispatch"]) == ("LR-99812", False)


def test_only_the_vendors_own_orders_and_cancelled_ones_drop_out(acx: Acx) -> None:
    from tests.test_purchase_orders import Ordered

    o = Ordered(acx)
    drain()
    assert portal_orders(o, o.q.vendor_b) == []  # the vendor who lost
    po_id = portal_orders(o)[0]["id"]
    stranger = register(acx)
    assert (
        acx.client.get(f"{PORTAL}/purchase-orders/{po_id}", headers=stranger.h).status_code == 404
    )
    assert acx.client.get(f"{PORTAL}/purchase-orders", headers=o.h).status_code == 403
    assert o.cancel(po_id, reason="Project on hold").status_code == 200
    assert portal_orders(o, status="open") == []
    [row] = portal_orders(o, status="cancelled")
    assert row["can_acknowledge"] is False
    d = acx.client.get(f"{PORTAL}/dashboard", headers=o.vendor.h).json()
    assert (d["awarded_pos"], d["deliveries_scheduled"]) == (0, 0)


def test_the_portal_shows_goods_received_invoiced_and_invoice_due(acx: Acx) -> None:
    """Prototype "Received" column, "Invoices submitted" box and "Invoice due" task: the
    company accepted 1000 of 4000 bags; the vendor invoices 600, leaving 400 to invoice."""
    from tests.test_invoices import Billing

    bill = Billing(acx)
    h = bill.vendor.h

    [po] = acx.client.get(f"{API}/portal/purchase-orders", headers=h).json()
    assert po["received_quantity"] == "1000.000" and po["invoiced_quantity"] == "0.000"
    assert po["to_invoice_quantity"] == "1000.000" and po["can_invoice"] is True
    dash = acx.client.get(f"{API}/portal/dashboard", headers=h).json()
    assert (dash["invoices_submitted"], dash["invoices_paid"]) == (0, 0)
    assert [a["kind"] for a in dash["action_required"]].count("invoice_due") == 1
    # VP-1 as the vendor sees it: 1000 bags received, all accepted, not yet due
    rating = dash["buyer_rating"]
    assert (rating["quality_pct"], rating["on_time_pct"], rating["price_pct"]) == (
        "100.0",
        None,
        None,
    )
    assert rating["score"] is not None and len(rating["companies"]) == 1

    assert bill.submit_as_vendor(qty="600").status_code == 201
    [po] = acx.client.get(f"{API}/portal/purchase-orders", headers=h).json()
    assert (po["invoiced_quantity"], po["to_invoice_quantity"]) == ("600.000", "400.000")
    [line] = po["lines"]
    assert (line["received_quantity"], line["to_invoice_quantity"]) == ("1000.000", "400.000")
    dash = acx.client.get(f"{API}/portal/dashboard", headers=h).json()
    assert dash["invoices_submitted"] == 1

    assert bill.submit_as_vendor(no="INV-SS-1002", qty="400").status_code == 201
    [po] = acx.client.get(f"{API}/portal/purchase-orders", headers=h).json()
    assert po["can_invoice"] is False and po["to_invoice_quantity"] == "0.000"
    dash = acx.client.get(f"{API}/portal/dashboard", headers=h).json()
    assert "invoice_due" not in [a["kind"] for a in dash["action_required"]]
