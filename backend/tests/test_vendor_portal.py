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
