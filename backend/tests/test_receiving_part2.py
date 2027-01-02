"""Receive Material, part 2: the Service GRN tab (work accepted at site against an
acknowledged service order), site purchases up to Rs 50,000 whose bill goes to Accounts
(BR-406), and the in-charge's confirmation queue across all three kinds of receipt."""

from __future__ import annotations

import json
import uuid
from datetime import date, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.core.db import owner_engine
from app.core.registry_state import get_registry
from tests.access_harness import Acx, Buyer
from tests.test_receiving import RCV, Receiving
from tests.test_service_orders import licence, lines_of, released, setup

API = "/api/v1"
TODAY = date.today()
PDF = ("sheet.pdf", b"%PDF-1.4 measurement", "application/pdf")


def entitle(b: Buyer, *caps: str) -> None:
    with owner_engine().begin() as conn:
        for cap in caps:
            conn.execute(
                text(
                    "INSERT INTO organisation_entitlements (org_id, capability_id, source)"
                    " VALUES (:o, :c, 'test') ON CONFLICT DO NOTHING"
                ),
                {"o": b.org_id, "c": cap},
            )


# -- service GRN ------------------------------------------------------------------------------


class Works:
    """An acknowledged service order (shuttering 100 sqm, painting 50.5 sqm, no project)."""

    def __init__(self, acx: Acx) -> None:
        self.acx = acx
        self.b, self.v, self.team = setup(acx)
        entitle(self.b, *get_registry().closure({"receiving.core"}))
        self.order = released(acx, self.b, self.v, self.team)
        self.shut, self.paint = lines_of(self.order)
        r = acx.client.post(
            f"{API}/service-orders/me/orders/{self.order['id']}/acknowledge", headers=self.v.h
        )
        assert r.status_code == 200, r.text
        self.eic = self.team["eic"]
        self.pm = self.team["pm"]

    def tab(self, h: dict[str, str] | None = None) -> dict[str, Any]:
        r = self.acx.client.get(f"{RCV}/service-orders", headers=h or self.eic)
        assert r.status_code == 200, r.text
        return dict(r.json())

    def mine(self, h: dict[str, str] | None = None) -> dict[str, Any]:
        [o] = [x for x in self.tab(h)["orders"] if x["order_id"] == self.order["id"]]
        return o

    def record(self, lines: dict[str, str], h: dict[str, str] | None = None, **form: Any) -> Any:
        return self.acx.client.post(
            f"{RCV}/service-orders/{self.order['id']}/service-grns",
            data={"lines": json.dumps(lines), **form},
            files=[("files", PDF)],
            headers=h or self.eic,
        )


@pytest.fixture
def works(acx: Acx) -> Works:
    return Works(acx)


def test_acknowledged_service_order_awaits_work_receipt(works: Works) -> None:
    o = works.mine()
    assert o["status"] == "acknowledged" and o["accepted_pct"] == 0
    assert [(x["ordered"], x["accepted"], x["balance"]) for x in o["lines"]] == [
        ("100.000", "0", "100.000"),
        ("50.500", "0", "50.500"),
    ]


def test_service_grn_accepts_work_up_to_the_balance(works: Works) -> None:
    r = works.record(
        {works.shut: "40", works.paint: "0"},
        measurement_ref="JMS-14",
        work_area="Block A, floor 1",
        contractor_rep="R. Singh",
    )
    assert r.status_code == 201, r.text
    g = r.json()
    assert g["number"].startswith(f"SGRN-{TODAY.year}-") and not g["confirmed"]
    assert [(x["service_code"], x["qty"]) for x in g["lines"]] == [("SRV-SHUT", "40.000")]
    assert [f["role"] for f in g["files"]] == ["measurement"]
    assert g["measurement_ref"] == "JMS-14"

    o = works.mine()
    assert [x["balance"] for x in o["lines"]] == ["60.000", "50.500"]
    assert o["service_grns"] == 1 and o["accepted_pct"] > 0

    assert works.record({works.shut: "60.001"}).status_code == 422  # above the balance
    assert works.record({works.shut: "0"}).status_code == 422  # nothing entered
    assert works.record({str(uuid.uuid4()): "1"}).status_code == 422  # not this order's line
    future = (TODAY + timedelta(days=1)).isoformat()
    assert works.record({works.shut: "1"}, received_on=future).status_code == 422
    assert works.record({works.shut: "60"}).status_code == 201  # the rest of it


def test_in_charge_confirms_a_service_grn_once(works: Works) -> None:
    g = works.record({works.paint: "10"}).json()
    queue = works.acx.client.get(f"{RCV}/confirmations", headers=works.pm).json()
    assert (g["id"], "service_grn") in [(x["id"], x["kind"]) for x in queue]

    url = f"{RCV}/service-grns/{g['id']}/confirm"
    officer = works.team["officer"]  # records receipts, does not confirm them
    assert works.acx.client.post(url, json={}, headers=officer).status_code == 403
    ok = works.acx.client.post(url, json={"remarks": "measured"}, headers=works.pm)
    assert ok.status_code == 200, ok.text
    assert ok.json()["confirmed"] and ok.json()["confirm_remarks"] == "measured"
    assert works.acx.client.post(url, json={}, headers=works.pm).status_code == 409
    queue = works.acx.client.get(f"{RCV}/confirmations", headers=works.pm).json()
    assert g["id"] not in [x["id"] for x in queue]


def test_store_people_do_not_see_work_orders_without_a_project(works: Works) -> None:
    _, store = works.acx.member(works.b, "store_in_charge")
    assert works.order["id"] not in [o["order_id"] for o in works.tab(store)["orders"]]


def test_without_service_orders_the_tab_is_not_available(acx: Acx) -> None:
    rcv = Receiving(acx)  # buys material only: no Service Orders licence
    r = acx.client.get(f"{RCV}/service-orders", headers=rcv.manager)
    assert r.status_code == 200 and r.json() == {"available": False, "orders": []}


# -- site purchases ---------------------------------------------------------------------------


class Site(Receiving):
    """Receive Material's company, with Bills & Payables for the site bills."""

    def __init__(self, acx: Acx, *, bills: bool = True) -> None:
        super().__init__(acx)
        if bills:
            licence(self.b, "payables.ledger")
        self.vendor_id = str(self.po.vendor.org_id)
        self.item_id = self.po.ready.item_id

    def buy(self, challan: str, h: dict[str, str] | None = None, **over: Any) -> Any:
        form = {
            "project_id": self.pid,
            "store_id": self.store,
            "vendor_org_id": self.vendor_id,
            "challan_no": challan,
            "challan_date": TODAY.isoformat(),
            "description": "Welding electrodes 3.15 mm",
            "qty": "10",
            "uom": "kg",
            "taxable_paise": str(30_000_00),
            "gst_bp": "1800",
            "bill_no": f"INV-{challan}",
            "department": "Civil",
            **over,
        }
        form = {k: v for k, v in form.items() if v is not None}
        return self.acx.client.post(
            f"{RCV}/site-purchases",
            data=form,
            files=[
                ("challan_files", ("challan.jpg", b"\xff\xd8\xff\xe0 photo", "image/jpeg")),
                ("invoice_files", ("bill.pdf", b"%PDF-1.4 bill", "application/pdf")),
            ],
            headers=h or self.manager,
        )

    def pending_bills(self) -> list[dict[str, Any]]:
        r = self.acx.client.get(f"{API}/payables/bills/pending", headers=self.b.admin)
        assert r.status_code == 200, r.text
        return list(r.json())


@pytest.fixture
def site(acx: Acx) -> Site:
    return Site(acx)


def test_site_challan_and_bill_go_to_accounts(site: Site) -> None:
    r = site.buy("SC-11")
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["number"].startswith(f"SPC-{TODAY.year}-")
    assert (p["taxable_paise"], p["gst_paise"], p["total_paise"]) == (
        30_000_00,
        5_400_00,
        35_400_00,
    )
    assert p["bill_no"] == "INV-SC-11" and not p["bill_awaited"] and not p["stock_updated"]
    assert sorted(f["role"] for f in p["files"]) == ["challan", "invoice"]
    assert p["vendor_name"] and p["department"] == "Civil" and not p["confirmed"]

    [bill] = [b for b in site.pending_bills() if b["ref"] == "INV-SC-11"]
    assert "site purchase" in bill["description"] and bill["project_id"] == site.pid
    assert bill["amount_paise"] == 35_400_00
    assert bill["due_date"] == (TODAY + timedelta(days=15)).isoformat()


def test_br406_limit_is_rs_50000_with_gst(site: Site) -> None:
    over = site.buy("SC-21", taxable_paise=str(42_400_00))  # 42,400 + 18% = 50,032
    assert over.status_code == 422 and "50,000" in over.text
    exact = site.buy("SC-22", taxable_paise=str(50_000_00), gst_bp="0")
    assert exact.status_code == 201, exact.text
    assert site.buy("SC-23", gst_bp="1000").status_code == 422  # not a GST rate


def test_site_purchase_rules(site: Site) -> None:
    assert site.buy("SC-31", vendor_org_id=str(uuid.uuid4())).status_code == 422  # not approved
    assert site.buy("SC-32").status_code == 201
    assert site.buy(" sc-32 ", bill_no="INV-OTHER").status_code == 409  # same challan again
    assert site.buy("SC-33", bill_no="INV-SC-32").status_code == 409  # same bill again
    future = (TODAY + timedelta(days=1)).isoformat()
    assert site.buy("SC-34", challan_date=future).status_code == 422
    _, other = site.acx.member(site.b, "store_in_charge")
    assert site.buy("SC-35", other).status_code == 404  # no store of theirs on this project


def test_bill_awaited_gets_a_system_number(site: Site) -> None:
    p = site.buy("SC-41", bill_no=None).json()
    assert p["bill_awaited"] and p["bill_no"] == f"SPB-{p['number'][-4:]}"


def test_material_from_the_master_goes_into_stock(site: Site) -> None:
    p = site.buy(
        "SC-51", description=None, uom=None, material_item_id=site.item_id, qty="20"
    ).json()
    assert p["stock_updated"] and p["uom"] == "bag" and p["description"] == "OPC 53 cement"
    [row] = site.stock()
    assert row["qty"] == "20.000" and row["rate_paise"] == 30_000_00 // 20


def test_site_purchase_needs_bills_and_payables(acx: Acx) -> None:
    site = Site(acx, bills=False)
    r = site.buy("SC-61")
    assert r.status_code == 422 and "Bills & Payables" in r.text


def test_one_queue_for_the_in_charge_and_the_count_boxes(site: Site) -> None:
    challan = site.challan("CH-71", "100").json()
    grn = site.grn(challan["id"], qty_received="100").json()
    p = site.buy("SC-71").json()
    pm = site.po.ready.approver

    queue = site.acx.client.get(f"{RCV}/confirmations", headers=pm).json()
    kinds = {(x["kind"], x["id"]) for x in queue}
    assert {("material_grn", grn["id"]), ("site_purchase", p["id"])} <= kinds
    assert site.acx.client.get(f"{RCV}/confirmations", headers=site.manager).status_code == 403

    boxes = site.get("summary", pm).json()
    assert boxes["site_purchases"] >= 1 and boxes["material_grns_recorded"] >= 1
    assert boxes["awaiting_confirmation"] == len(queue)

    url = f"{RCV}/site-purchases/{p['id']}/confirm"
    assert site.acx.client.post(url, json={}, headers=pm).status_code == 200
    assert site.acx.client.post(url, json={}, headers=pm).status_code == 409
    listed = site.get("site-purchases", site.manager).json()
    assert [x["confirmed"] for x in listed if x["id"] == p["id"]] == [True]


# -- a contractor who said yes on the telephone (2 Jan 2027) ----------------------------------


def _audit(org_id: Any, action: str) -> list[Any]:
    with owner_engine().connect() as conn:
        return list(
            conn.execute(
                text(
                    "SELECT actor_user_id, data FROM audit_events WHERE org_id = :o AND action = :a"
                ),
                {"o": org_id, "a": action},
            ).all()
        )


def test_a_yes_on_the_phone_lets_the_work_be_received(acx: Acx) -> None:
    b, v, team = setup(acx)
    entitle(b, *get_registry().closure({"receiving.core"}))
    order = released(acx, b, v, team)
    at = f"{API}/service-orders/{order['id']}"
    tab = acx.client.get(f"{RCV}/service-orders", headers=team["eic"]).json()["orders"]
    assert order["id"] not in [x["order_id"] for x in tab]  # not accepted: nothing to receive
    assert acx.client.post(f"{at}/complete", headers=team["officer"]).status_code == 409

    # Who may not create orders may not record it either.
    _, accounts = acx.member(b, "accounts_finance")
    assert (
        acx.client.post(f"{at}/accepted-for-vendor", json={}, headers=accounts).status_code == 403
    )

    r = acx.client.post(
        f"{at}/accepted-for-vendor",
        json={"note": "Confirmed on the phone by R. Singh"},
        headers=team["officer"],
    )
    assert r.status_code == 200, r.text
    o = r.json()
    assert o["status"] == "acknowledged" and o["acknowledged_for_vendor"] is True
    assert o["acknowledged_note"] == "Confirmed on the phone by R. Singh"
    [row] = _audit(b.org_id, "service_orders.order_accepted_for_vendor")
    assert "R. Singh" in row.data["note"]

    # The work can now be received at site, and the order completed.
    tab = acx.client.get(f"{RCV}/service-orders", headers=team["eic"]).json()["orders"]
    assert order["id"] in [x["order_id"] for x in tab]
    shut, paint = lines_of(order)
    got = acx.client.post(
        f"{RCV}/service-orders/{order['id']}/service-grns",
        data={"lines": json.dumps({shut: "40", paint: "0"}), "measurement_ref": "JMS-1"},
        files=[("files", PDF)],
        headers=team["eic"],
    )
    assert got.status_code == 201, got.text

    # The contractor sees it accepted, but not the company's own note; it cannot accept twice.
    mine = acx.client.get(f"{API}/service-orders/me/orders/{order['id']}", headers=v.h).json()
    assert mine["status"] in ("acknowledged", "in_progress") and "acknowledged_note" not in mine
    again = acx.client.post(
        f"{API}/service-orders/me/orders/{order['id']}/acknowledge", headers=v.h
    )
    assert again.status_code == 409 and "already recorded" in again.json()["detail"]
    twice = acx.client.post(f"{at}/accepted-for-vendor", json={}, headers=team["officer"])
    assert twice.status_code == 409 and "already accepted" in twice.json()["detail"]


def test_only_a_released_order_can_be_recorded_as_accepted(acx: Acx) -> None:
    b, v, team = setup(acx)
    from tests.test_service_orders import order_body, post

    draft = post(acx, team["officer"], "", **order_body(v, team["items"])).json()
    r = post(acx, team["officer"], f"/{draft['id']}/accepted-for-vendor")
    assert r.status_code == 409 and "only a released order" in r.json()["detail"]
    order = released(acx, b, v, team)
    ok = acx.client.post(f"{API}/service-orders/me/orders/{order['id']}/acknowledge", headers=v.h)
    assert ok.status_code == 200  # the contractor accepted in the portal itself
    r = post(acx, team["officer"], f"/{order['id']}/accepted-for-vendor")
    assert r.status_code == 409 and "already accepted" in r.json()["detail"]
    view = acx.client.get(f"{API}/service-orders/{order['id']}", headers=team["officer"]).json()
    assert view["acknowledged_for_vendor"] is False  # the contractor's own yes


# -- files kept with a receipt can be opened again (2 Jan 2027) -------------------------------


def _open(acx: Acx, path: str, h: dict[str, str]) -> Any:
    r = acx.client.get(path, headers=h)
    if r.status_code != 200:
        return r
    return acx.client.get(r.json()["url"], headers=h)


def test_the_measurement_sheet_of_a_service_grn_opens(works: Works) -> None:
    g = works.record({works.shut: "10", works.paint: "0"}).json()
    [f] = g["files"]
    path = f"{RCV}/service-grns/{g['id']}/files/{f['document_id']}"
    got = _open(works.acx, path, works.eic)
    assert got.status_code == 200 and got.content == PDF[1]
    # A file of another receipt is not reached through this one.
    other = f"{RCV}/service-grns/{g['id']}/files/{uuid.uuid4()}"
    assert works.acx.client.get(other, headers=works.eic).status_code == 404


def test_the_bill_and_challan_of_a_site_purchase_open(site: Site) -> None:
    p = site.buy("SC-FILES").json()
    files = {f["role"]: f for f in p["files"]}
    bill = _open(
        site.acx,
        f"{RCV}/site-purchases/{p['id']}/files/{files['invoice']['document_id']}",
        site.manager,
    )
    assert bill.status_code == 200 and bill.content == b"%PDF-1.4 bill"
    photo = _open(
        site.acx,
        f"{RCV}/site-purchases/{p['id']}/files/{files['challan']['document_id']}",
        site.manager,
    )
    assert photo.status_code == 200 and photo.content.startswith(b"\xff\xd8")


def test_the_file_of_a_delivery_challan_opens(site: Site) -> None:
    c = site.challan("CH-FILE", "10").json()
    got = _open(site.acx, f"{RCV}/challans/{c['id']}/file", site.manager)
    assert got.status_code == 200 and got.content == b"%PDF-1.4 challan"
