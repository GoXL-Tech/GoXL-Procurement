"""Service orders and RA bills, part 1 (prototype Service Orders screen)."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

from sqlalchemy import text

from app.core.db import owner_engine
from tests.access_harness import Acx, Buyer
from tests.vendor_helpers import Vendor, approved_relationship, register

API = "/api/v1"
TODAY = date.today().isoformat()


def licence(b: Buyer, *caps: str) -> None:
    with owner_engine().begin() as conn:
        for cap in caps:
            conn.execute(
                text(
                    "INSERT INTO organisation_entitlements (org_id, capability_id, source)"
                    " VALUES (:o, :c, 'test') ON CONFLICT DO NOTHING"
                ),
                {"o": b.org_id, "c": cap},
            )


def service_item(acx: Acx, b: Buyer, code: str, unit: str = "sqm") -> str:
    r = acx.client.post(
        f"{API}/services/items",
        json={"service_code": code, "title": f"Work {code}", "unit": unit, "sac_code": "995421"},
        headers=b.admin,
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def setup(acx: Acx, *, standards: bool = True) -> tuple[Buyer, Vendor, dict[str, Any]]:
    """A company with an approved vendor, two services, and its staff; with `standards`,
    its standard TDS (2%, 194C company) and retention (5%) are set (founder, S1 / S2)."""
    b, v, _ = approved_relationship(acx)
    licence(b, "services.catalogue", "payables.ledger", "service_orders.orders")
    if standards:
        r = acx.client.put(
            f"{API}/service-orders/standards",
            json={"tds_section": "194C_company", "retention_bp": 500},
            headers=b.admin,
        )
        assert r.status_code == 200, r.text
    team = {
        "items": [service_item(acx, b, "SRV-SHUT"), service_item(acx, b, "SRV-PAINT")],
        "officer": acx.member(b, "procurement_officer")[1],
        "eic": acx.member(b, "engineer_in_charge")[1],
        "pm": acx.member(b, "project_manager")[1],
    }
    return b, v, team


def order_body(v: Vendor, items: list[str], **over: Any) -> dict[str, Any]:
    return {
        "vendor_org_id": str(v.org_id),
        "title": "Shuttering and painting, Block A",
        "site": "Block A",
        "gst_bp": 1800,
        "tds_bp": 200,
        "retention_bp": 500,
        "lines": [
            {"item_id": items[0], "qty": "100", "rate_paise": 45000},  # Rs 450 / sqm
            {"item_id": items[1], "qty": "50.5", "rate_paise": 12000},
        ],
        **over,
    }


def post(acx: Acx, h: dict[str, str], path: str, **body: Any) -> Any:
    return acx.client.post(f"{API}/service-orders{path}", json=body, headers=h)


def approve_all(acx: Acx, b: Buyer, request_id: str) -> None:
    while acx.client.get(f"{API}/approvals/{request_id}", headers=b.admin).json()["status"] != (
        "approved"
    ):
        r = acx.client.post(f"{API}/approvals/{request_id}/approve", json={}, headers=b.admin)
        assert r.status_code == 200, r.text


def released(acx: Acx, b: Buyer, v: Vendor, team: dict[str, Any], **over: Any) -> dict[str, Any]:
    r = post(acx, team["officer"], "", **order_body(v, team["items"], **over))
    assert r.status_code == 201, r.text
    order = r.json()
    r = post(acx, team["officer"], f"/{order['id']}/submit")
    assert r.status_code == 200, r.text
    if r.json()["status"] == "pending_approval":
        approve_all(acx, b, r.json()["approval_request_id"])
    r = post(acx, team["officer"], f"/{order['id']}/release")
    assert r.status_code == 200, r.text
    return dict(r.json())


# -- orders ----------------------------------------------------------------------------------


def test_order_from_service_master_lines_with_its_money(acx: Acx) -> None:
    _, v, team = setup(acx)
    r = post(acx, team["officer"], "", **order_body(v, team["items"]))
    assert r.status_code == 201, r.text
    o = r.json()
    assert o["status"] == "draft" and o["order_no"].startswith("SO-")
    assert [(x["service_code"], x["unit"], x["sac_code"]) for x in o["lines"]] == [
        ("SRV-SHUT", "sqm", "995421"),
        ("SRV-PAINT", "sqm", "995421"),
    ]
    # 100 x 450 + 50.5 x 120 = 45,000 + 6,060 = Rs 51,060
    assert o["value_paise"] == 5_106_000
    assert o["totals"] == {
        "taxable_paise": 5_106_000,
        "gst_paise": 919_080,  # 18 %
        "tds_paise": 102_120,  # 2 %
        "retention_paise": 255_300,  # 5 %
        "net_paise": 5_106_000 + 919_080 - 102_120 - 255_300,
    }


def test_orders_go_through_approval_and_release(acx: Acx) -> None:
    b, v, team = setup(acx)
    o = post(acx, team["officer"], "", **order_body(v, team["items"])).json()
    assert post(acx, team["officer"], f"/{o['id']}/release").status_code == 409  # draft
    sub = post(acx, team["officer"], f"/{o['id']}/submit").json()
    assert sub["status"] == "pending_approval"
    approval = acx.client.get(f"{API}/approvals/{sub['approval_request_id']}", headers=b.admin)
    assert approval.json()["ladder"] == "order"
    approve_all(acx, b, sub["approval_request_id"])
    r = post(acx, team["officer"], f"/{o['id']}/release")
    assert r.status_code == 200 and r.json()["status"] == "released"
    with owner_engine().connect() as conn:
        events = (
            conn.execute(
                text(
                    "SELECT payload FROM outbox_events WHERE org_id = :o"
                    " AND event_type = 'service_orders.quantity_ordered' ORDER BY id"
                ),
                {"o": b.org_id},
            )
            .scalars()
            .all()
        )
    assert [(e["item_id"], e["qty"]) for e in events] == [
        (team["items"][0], "100.000"),
        (team["items"][1], "50.500"),
    ]
    # Released lines are fixed.
    r = acx.client.patch(
        f"{API}/service-orders/{o['id']}", json={"title": "Changed"}, headers=team["officer"]
    )
    assert r.status_code == 409


def test_order_rules(acx: Acx) -> None:
    b, v, team = setup(acx)
    items = team["items"]
    bad = [
        {"lines": [{"item_id": items[0], "qty": "0", "rate_paise": 100}]},
        {"lines": [{"item_id": str(uuid.uuid4()), "qty": "1", "rate_paise": 100}]},
        {"lines": [{"item_id": items[0], "qty": "1", "rate_paise": 100}] * 2},
        {"end_date": TODAY, "start_date": (date.today() + timedelta(days=5)).isoformat()},
    ]
    for over in bad:
        r = post(acx, team["officer"], "", **order_body(v, items, **over))
        assert r.status_code == 422, (over, r.text)
    acx.client.post(f"{API}/services/items/{items[0]}/deactivate", json={}, headers=b.admin)
    r = post(acx, team["officer"], "", **order_body(v, items))
    assert r.status_code == 422 and "switched off" in r.json()["detail"]
    stranger = register(acx)
    r = post(
        acx,
        team["officer"],
        "",
        **order_body(stranger, items, lines=[{"item_id": items[1], "qty": "1", "rate_paise": 100}]),
    )
    assert r.status_code == 404  # not this company's vendor


def test_drafts_can_be_changed_and_cancelled(acx: Acx) -> None:
    _, v, team = setup(acx)
    o = post(acx, team["officer"], "", **order_body(v, team["items"])).json()
    r = acx.client.patch(
        f"{API}/service-orders/{o['id']}",
        json={"retention_bp": 1000, "lines": [
            {"item_id": team["items"][0], "qty": "10", "rate_paise": 45000}]},
        headers=team["officer"],
    )  # fmt: skip
    assert r.status_code == 200, r.text
    assert r.json()["value_paise"] == 450_000 and len(r.json()["lines"]) == 1
    assert post(acx, team["officer"], f"/{o['id']}/cancel", reason="").status_code == 422
    r = post(acx, team["officer"], f"/{o['id']}/cancel", reason="Not needed")
    assert r.json()["status"] == "cancelled"


# -- RA bills --------------------------------------------------------------------------------


def lines_of(order: dict[str, Any]) -> list[str]:
    return [x["id"] for x in order["lines"]]


def test_vendor_acknowledges_and_bills_then_certify_and_approve(acx: Acx) -> None:
    b, v, team = setup(acx)
    o = released(acx, b, v, team)
    shut, paint = lines_of(o)
    mine = acx.client.get(f"{API}/service-orders/me/orders", headers=v.h).json()
    assert [x["order_no"] for x in mine] == [o["order_no"]]
    assert mine[0]["company_org_id"] == str(b.org_id)
    # A bill before acknowledging is refused.
    early = acx.client.post(
        f"{API}/service-orders/me/orders/{o['id']}/ra-bills",
        json={"bill_date": TODAY, "quantities": {shut: "10"}},
        headers=v.h,
    )
    assert early.status_code == 409
    r = acx.client.post(f"{API}/service-orders/me/orders/{o['id']}/acknowledge", headers=v.h)
    assert r.status_code == 200
    r = acx.client.post(
        f"{API}/service-orders/me/orders/{o['id']}/ra-bills",
        json={"bill_date": TODAY, "quantities": {shut: "40", paint: "0"}, "note": "Floor 1"},
        headers=v.h,
    )
    assert r.status_code == 201, r.text
    bill = r.json()
    assert bill["bill_no"].startswith("RA-") and bill["status"] == "submitted"
    assert bill["submitted_by_vendor"] is True
    # 40 x 450 = Rs 18,000; GST 3,240; TDS 360; retention 900; net 19,980
    assert (bill["taxable_paise"], bill["net_paise"]) == (1_800_000, 1_998_000)

    view = acx.client.get(f"{API}/service-orders/{o['id']}", headers=team["officer"]).json()
    assert view["status"] == "in_progress"
    assert [str(x["balance"]) for x in view["lines"]] == ["60.000", "50.500"]

    # The Engineer-in-charge corrects the measurement to 38 and certifies.
    assert post(acx, team["eic"], f"/ra-bills/{bill['id']}/approve").status_code == 403
    r = post(acx, team["eic"], f"/ra-bills/{bill['id']}/certify", note="Measured on site",
             quantities={shut: "38"})  # fmt: skip
    assert r.status_code == 200, r.text
    assert r.json()["measurement_corrected"] is True
    assert r.json()["taxable_paise"] == 1_710_000
    r = post(acx, team["pm"], f"/ra-bills/{bill['id']}/approve")
    assert r.status_code == 200 and r.json()["status"] == "approved"
    vendor_view = acx.client.get(f"{API}/service-orders/me/orders/{o['id']}", headers=v.h).json()
    assert vendor_view["bills"][0]["status"] == "approved"
    assert "approval_request_id" not in vendor_view


def test_a_bill_never_goes_above_the_balance(acx: Acx) -> None:
    b, v, team = setup(acx)
    o = released(acx, b, v, team)
    shut, _ = lines_of(o)
    first = post(acx, team["officer"], f"/{o['id']}/ra-bills", bill_date=TODAY,
                 quantities={shut: "90"})  # fmt: skip
    assert first.status_code == 201
    r = post(acx, team["officer"], f"/{o['id']}/ra-bills", bill_date=TODAY,
             quantities={shut: "10.001"})  # fmt: skip
    assert r.status_code == 422 and "balance" in r.json()["detail"]
    # A rejected bill frees its quantity again.
    r = post(acx, team["eic"], f"/ra-bills/{first.json()['id']}/reject", reason="Wrong floor")
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    r = post(acx, team["officer"], f"/{o['id']}/ra-bills", bill_date=TODAY,
             quantities={shut: "100"})  # fmt: skip
    assert r.status_code == 201


def test_completing_an_order_and_the_summary(acx: Acx) -> None:
    b, v, team = setup(acx)
    o = released(acx, b, v, team)
    assert post(acx, team["officer"], f"/{o['id']}/complete").status_code == 409  # not acknowledged
    acx.client.post(f"{API}/service-orders/me/orders/{o['id']}/acknowledge", headers=v.h)
    post(acx, team["officer"], f"/{o['id']}/ra-bills", bill_date=TODAY,
         quantities={lines_of(o)[0]: "10"})  # fmt: skip
    s = acx.client.get(f"{API}/service-orders/summary", headers=team["officer"]).json()
    assert s["in_progress"] == 1 and s["bills_to_certify_or_approve"] == 1
    elsewhere = acx.client.get(
        f"{API}/service-orders/summary",
        params={"project_id": "00000000-0000-0000-0000-000000000001"},
        headers=team["officer"],
    ).json()
    assert elsewhere["in_progress"] == 0 and elsewhere["value_billed_paise"] == 0
    assert s["value_billed_paise"] == 450_000 and s["retention_held_paise"] == 22_500
    r = post(acx, team["officer"], f"/{o['id']}/complete")
    assert r.status_code == 200 and r.json()["status"] == "completed"


# -- rights and privacy ----------------------------------------------------------------------


def test_rights_follow_the_role_table(acx: Acx) -> None:
    b, v, team = setup(acx)
    _, store = acx.member(b, "store_manager")
    assert acx.client.get(f"{API}/service-orders", headers=store).status_code == 403
    _, accounts = acx.member(b, "accounts_finance")
    assert acx.client.get(f"{API}/service-orders", headers=accounts).status_code == 200
    r = post(acx, accounts, "", **order_body(v, team["items"]))
    assert r.status_code == 403  # Accounts may look, not create


def test_vendors_see_only_their_own_orders(acx: Acx) -> None:
    b, v, team = setup(acx)
    o = released(acx, b, v, team)
    other = register(acx)
    assert acx.client.get(f"{API}/service-orders/me/orders", headers=other.h).json() == []
    assert (
        acx.client.get(f"{API}/service-orders/me/orders/{o['id']}", headers=other.h).status_code
        == 404
    )
    r = acx.client.post(f"{API}/service-orders/me/orders/{o['id']}/acknowledge", headers=other.h)
    assert r.status_code == 404
    # Drafts are never shown to the vendor.
    draft = post(acx, team["officer"], "", **order_body(v, team["items"])).json()
    ids = [x["id"] for x in acx.client.get(f"{API}/service-orders/me/orders", headers=v.h).json()]
    assert draft["id"] not in ids and o["id"] in ids


def test_unlicensed_company_does_not_see_the_module(acx: Acx) -> None:
    b, _, _ = approved_relationship(acx)
    assert acx.client.get(f"{API}/service-orders", headers=b.admin).status_code == 404


# -- founder, S1 / S2: the company's standard TDS and retention ----------------------------


def test_no_order_is_released_before_the_company_sets_its_standard_tds_and_retention(
    acx: Acx,
) -> None:
    b, v, team = setup(acx, standards=False)
    got = acx.client.get(f"{API}/service-orders/standards", headers=team["officer"]).json()
    assert got["set"] is False and [c["code"] for c in got["tds_choices"]] == [
        "194C_individual",
        "194C_company",
        "194J",
        "none",
    ]
    body = order_body(v, team["items"])
    del body["tds_bp"], body["retention_bp"]
    o = post(acx, team["officer"], "", **body).json()
    assert (o["tds_section"], o["tds_bp"], o["retention_bp"]) == ("none", 0, 0)
    sub = post(acx, team["officer"], f"/{o['id']}/submit").json()
    approve_all(acx, b, sub["approval_request_id"])
    r = post(acx, team["officer"], f"/{o['id']}/release")
    assert r.status_code == 409 and "standard TDS and retention" in r.json()["detail"]

    # Only the Super Admin sets it (by default); the order form can still choose.
    std = {"tds_section": "194J", "retention_bp": 1000}
    assert (
        acx.client.put(
            f"{API}/service-orders/standards", json=std, headers=team["officer"]
        ).status_code
        == 403
    )
    bad = {"tds_section": "194Q", "retention_bp": 500}
    assert (
        acx.client.put(f"{API}/service-orders/standards", json=bad, headers=b.admin).status_code
        == 422
    )
    r = acx.client.put(f"{API}/service-orders/standards", json=std, headers=b.admin)
    assert r.status_code == 200 and (r.json()["tds_bp"], r.json()["retention_bp"]) == (1000, 1000)
    assert post(acx, team["officer"], f"/{o['id']}/release").json()["status"] == "released"

    # A new order takes the standard; it may pick another TDS choice for itself.
    o2 = post(acx, team["officer"], "", **body).json()
    assert (o2["tds_section"], o2["tds_bp"], o2["retention_bp"]) == ("194J", 1000, 1000)
    o3 = post(acx, team["officer"], "", **{**body, "tds_section": "194C_individual"}).json()
    assert (o3["tds_section"], o3["tds_bp"]) == ("194C_individual", 100)
    clash = post(acx, team["officer"], "", **{**body, "tds_section": "194J", "tds_bp": 200})
    assert clash.status_code == 422
    with owner_engine().connect() as conn:
        actions = conn.scalars(
            text(
                "SELECT action FROM audit_events WHERE org_id = :o"
                " AND action = 'service_orders.standards_set'"
            ),
            {"o": b.org_id},
        ).all()
    assert len(actions) == 1
