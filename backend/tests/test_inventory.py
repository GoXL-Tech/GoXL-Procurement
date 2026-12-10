"""Inventory & Assets: stores and sites, stock, assets, reusable material.

Rules pinned here come from the prototype ("Inventory & Assets", "Department Views -
Stores") and the documents: store roles act only for their own stores (BR-404), move stock /
edit assets rights from role-screen-access.md, stock never below zero.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from tests.access_harness import Acx, Buyer
from tests.test_service_order_links import project
from tests.test_service_orders import licence

API = "/api/v1"
INV = f"{API}/inventory"


class Site:
    """A licensed company with one active EPC project and its main store."""

    def __init__(self, acx: Acx) -> None:
        self.acx = acx
        self.b: Buyer = acx.buyer()
        licence(self.b, "inventory.core", "materials.catalogue")
        self.pid = project(acx, self.b)
        self.manager_id, self.manager = acx.member(self.b, "store_manager")
        self.incharge_id, self.incharge = acx.member(self.b, "store_in_charge")
        self.store = self.add_store(
            "Main store",
            manager_user_id=str(self.manager_id),
            in_charge_user_id=str(self.incharge_id),
        )["id"]

    def add_store(self, name: str, pid: str | None = None, **over: Any) -> dict[str, Any]:
        body = {"project_id": pid or self.pid, "name": name, "kind": "Site store", **over}
        r = self.acx.client.post(f"{INV}/stores", json=body, headers=self.b.admin)
        assert r.status_code == 201, r.text
        return dict(r.json())

    def assign(self, pid: str, user_id: uuid.UUID, role: str) -> None:
        r = self.acx.client.post(
            f"{API}/projects/{pid}/team",
            json={"user_id": str(user_id), "project_role": role},
            headers=self.b.admin,
        )
        assert r.status_code in (200, 201, 204), r.text

    def get(self, h: dict[str, str], path: str, **params: Any) -> Any:
        return self.acx.client.get(f"{INV}/{path}", params=params, headers=h)

    def post(self, h: dict[str, str], path: str, body: Any = None) -> Any:
        return self.acx.client.post(f"{INV}/{path}", json=body, headers=h)


@pytest.fixture
def site(acx: Acx) -> Site:
    return Site(acx)


def names(rows: list[dict[str, Any]]) -> list[str]:
    return sorted(r["name"] for r in rows)


# -- step 1: stores and sites ------------------------------------------------------------


def test_stores_are_added_by_the_super_admin_with_the_projects_kinds(site: Site) -> None:
    acx, b = site.acx, site.b
    kinds = site.get(b.admin, "store-kinds", project_id=site.pid).json()
    assert kinds["suggested"] == [
        "Site store",
        "Yard / laydown",
        "Fabrication shop store",
        "Site office",
        "Service desk",
    ]
    yard = site.add_store("Yard", kind="Yard / laydown")
    assert (yard["kind"], yard["manager_user_id"], yard["project_code"]) == (
        "Yard / laydown",
        None,
        yard["project_code"],
    )
    again = site.post(
        b.admin, "stores", {"project_id": site.pid, "name": "yard", "kind": "Site store"}
    )
    assert again.status_code == 409  # one name per project, any case
    odd = site.post(b.admin, "stores", {"project_id": site.pid, "name": "X", "kind": "Garage"})
    assert odd.status_code == 409
    _, pm = acx.member(b, "project_manager")
    r = site.post(pm, "stores", {"project_id": site.pid, "name": "Mine", "kind": "Site store"})
    assert r.status_code == 403  # setting up stores is the Super Admin's
    closed = project(acx, b, status="closed")
    r = site.post(b.admin, "stores", {"project_id": closed, "name": "Late", "kind": "Site store"})
    assert r.status_code == 409


def test_the_people_named_must_hold_the_store_roles(site: Site) -> None:
    acx, b = site.acx, site.b
    officer_id, _ = acx.member(b, "procurement_officer")
    r = site.post(
        b.admin,
        "stores",
        {
            "project_id": site.pid,
            "name": "Yard",
            "kind": "Site store",
            "manager_user_id": str(officer_id),
        },
    )
    assert r.status_code == 409 and "Store Manager" in r.json()["detail"]
    r = site.post(
        b.admin,
        "stores",
        {
            "project_id": site.pid,
            "name": "Yard",
            "kind": "Site store",
            "in_charge_user_id": str(site.manager_id),
        },
    )
    assert r.status_code == 409 and "Store In-charge" in r.json()["detail"]


def test_store_roles_see_only_their_own_stores(site: Site) -> None:
    acx, b = site.acx, site.b
    other_pid = project(acx, b)
    site.add_store("Yard")
    site.add_store("Halol store", pid=other_pid)
    assert names(site.get(site.manager, "stores").json()) == ["Main store"]
    assert names(site.get(site.incharge, "stores").json()) == ["Main store"]
    assert names(site.get(b.admin, "stores").json()) == ["Halol store", "Main store", "Yard"]
    yard = next(s for s in site.get(b.admin, "stores").json() if s["name"] == "Yard")
    assert site.get(site.manager, f"stores/{yard['id']}").status_code == 404

    # A Project Manager sees the stores of the projects they are on.
    pm_id, pm = acx.member(b, "project_manager")
    assert site.get(pm, "stores").json() == []
    site.assign(site.pid, pm_id, "project_manager")
    assert names(site.get(pm, "stores").json()) == ["Main store", "Yard"]
    assert names(site.get(pm, "stores", project_id=other_pid).json()) == []
    # Someone without the screen right gets nothing.
    _, dh = acx.member(b, "department_head")
    assert site.get(dh, "stores").status_code == 403


def test_replacing_the_manager_moves_the_store_to_the_new_one(site: Site) -> None:
    acx, b = site.acx, site.b
    new_id, new = acx.member(b, "store_manager")
    r = acx.client.patch(
        f"{INV}/stores/{site.store}",
        json={"manager_user_id": str(new_id), "name": "Main store - Dahej"},
        headers=b.admin,
    )
    assert r.status_code == 200, r.text
    assert r.json()["manager_user_id"] == str(new_id)
    assert site.get(site.manager, "stores").json() == []
    assert names(site.get(new, "stores").json()) == ["Main store - Dahej"]
    actions = [a for a, _ in acx.audit(b.org_id)]
    assert "inventory.store_added" in actions and "inventory.store_changed" in actions


def test_other_screens_can_read_a_projects_stores(site: Site) -> None:
    from app.core.db import tenant_session
    from app.core.principal import OrgKind
    from app.modules.inventory.public import stores_of

    with tenant_session(org_id=site.b.org_id, org_kind=OrgKind.BUYER) as db:
        [store] = stores_of(db, uuid.UUID(site.pid))
    assert (store.name, store.kind, store.active) == ("Main store", "Site store", True)


# -- step 2: stock --------------------------------------------------------------------------


def material(site: Site, code: str = "CEM-OPC53") -> str:
    r = site.acx.client.post(
        f"{API}/materials/items",
        json={"item_code": code, "description": "OPC 53 cement", "uom": "Bag", "hsn_code": "2523"},
        headers=site.b.admin,
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def add_cement(site: Site, h: dict[str, str] | None = None, store: str | None = None) -> Any:
    return site.post(
        h or site.manager,
        "stock",
        {
            "store_id": store or site.store,
            "material_item_id": material(site) if store is None else None,
            "item_code": None if store is None else "CEM-OPC53",
            "description": None if store is None else "OPC 53 cement",
            "rate_paise": 380_00,
            "min_qty": "100",
            "opening_qty": "500",
        },
    )


def test_a_store_item_from_material_master_with_opening_stock(site: Site) -> None:
    r = add_cement(site)
    assert r.status_code == 201, r.text
    item = r.json()
    assert (item["item_code"], item["description"], item["uom"], item["hsn_code"]) == (
        "CEM-OPC53",
        "OPC 53 cement",
        "Bag",
        "2523",
    )
    assert (item["qty"], item["min_qty"], item["status"]) == ("500.000", "100.000", "ok")
    assert item["value_paise"] == 500 * 380_00
    [move] = item["recent_moves"]
    assert (move["kind"], move["qty"], move["reference"]) == ("opening", "500.000", "Opening stock")
    again = site.post(
        site.manager,
        "stock",
        {"store_id": site.store, "item_code": "CEM-OPC53", "description": "x", "rate_paise": 1},
    )
    assert again.status_code == 409  # one row per item per store
    # A new consumable gets the next CON- code.
    r = site.post(
        site.manager,
        "stock",
        {
            "store_id": site.store,
            "description": "Safety helmets - ISI",
            "uom": "Nos",
            "rate_paise": 185_00,
            "min_qty": "60",
        },
    )
    assert r.json()["item_code"] == "CON-101" and r.json()["status"] == "out_of_stock"


def test_issue_return_and_count_follow_the_prototype(site: Site) -> None:
    item = add_cement(site).json()["id"]
    over = site.post(site.manager, f"stock/{item}/issue", {"qty": "501", "party": "Civil"})
    assert over.status_code == 409 and "on hand" in over.json()["detail"]
    r = site.post(site.manager, f"stock/{item}/issue", {"qty": "450", "party": "Civil - Raft B"})
    assert r.status_code == 200 and (r.json()["qty"], r.json()["status"]) == ("50.000", "low")
    r = site.post(site.manager, f"stock/{item}/return", {"qty": "10", "party": "Civil - Raft B"})
    assert r.json()["qty"] == "60.000"
    nobody = site.post(site.manager, f"stock/{item}/issue", {"qty": "1", "party": ""})
    assert nobody.status_code == 422
    # A count difference needs a reason; the minimum can change at the same time.
    no_reason = site.post(site.manager, f"stock/{item}/count", {"counted_qty": "58"})
    assert no_reason.status_code == 409
    r = site.post(
        site.manager,
        f"stock/{item}/count",
        {"counted_qty": "58", "min_qty": "5", "reason": "2 bags hardened"},
    )
    assert (r.json()["qty"], r.json()["min_qty"], r.json()["status"]) == (
        "58.000",
        "5.000",
        "excess",
    )
    kinds = [m["kind"] for m in r.json()["recent_moves"]]
    assert kinds == ["adjust", "return", "issue", "opening"]
    ledger = site.get(site.manager, "stock-ledger", item_code="CEM-OPC53").json()
    assert (ledger[0]["kind"], ledger[0]["qty"], ledger[0]["balance_after"]) == (
        "adjust",
        "-2.000",
        "58.000",
    )
    assert site.get(site.manager, "stock", status="excess").json()[0]["id"] == item


def test_a_transfer_moves_stock_and_re_averages_the_rate(site: Site) -> None:
    acx, b = site.acx, site.b
    item = add_cement(site).json()["id"]
    other_pid = project(acx, b)
    halol = site.add_store("Halol store", pid=other_pid, manager_user_id=str(site.manager_id))["id"]
    # Halol already holds 100 bags at Rs 400.
    site.post(
        site.manager,
        "stock",
        {
            "store_id": halol,
            "item_code": "CEM-OPC53",
            "description": "OPC 53 cement",
            "uom": "Bag",
            "rate_paise": 400_00,
            "opening_qty": "100",
        },
    )
    same = site.post(
        site.manager, f"stock/{item}/transfer", {"to_store_id": site.store, "qty": "1"}
    )
    assert same.status_code == 409
    r = site.post(site.manager, f"stock/{item}/transfer", {"to_store_id": halol, "qty": "100"})
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["reference"].startswith("TRF-")
    assert t["from"]["qty"] == "400.000" and t["to"]["qty"] == "200.000"
    assert t["to"]["rate_paise"] == 390_00  # (100 x 400 + 100 x 380) / 200
    # Surplus of the same item elsewhere is shown on the item.
    detail = site.get(site.manager, f"stock/{t['to']['id']}").json()
    [spare] = detail["surplus_elsewhere"]
    assert (spare["store_id"], spare["spare_qty"]) == (site.store, "300.000")
    # A store the person cannot see is not a target.
    yard = site.add_store("Yard")["id"]
    r = site.post(site.manager, f"stock/{item}/transfer", {"to_store_id": yard, "qty": "1"})
    assert r.status_code == 404


def test_who_may_move_stock(site: Site) -> None:
    acx, b = site.acx, site.b
    item = add_cement(site).json()["id"]
    # The Store In-charge only receives material: sees stock, cannot move it.
    assert site.get(site.incharge, f"stock/{item}").status_code == 200
    r = site.post(site.incharge, f"stock/{item}/issue", {"qty": "1", "party": "Civil"})
    assert r.status_code == 403
    # Another store's manager does not see this store's stock at all.
    _, stranger = acx.member(b, "store_manager")
    assert site.get(stranger, f"stock/{item}").status_code == 404
    assert site.get(stranger, "stock").json() == []
    r = site.post(stranger, f"stock/{item}/issue", {"qty": "1", "party": "Civil"})
    assert r.status_code == 404
    # An Engineer-in-charge on the project may move it; the CEO only looks.
    eic_id, eic = acx.member(b, "engineer_in_charge")
    site.assign(site.pid, eic_id, "engineer_in_charge")
    r = site.post(eic, f"stock/{item}/issue", {"qty": "5", "party": "Mechanical"})
    assert r.status_code == 200
    _, ceo = acx.member(b, "ceo")
    assert site.get(ceo, "stock").status_code == 200
    assert site.post(ceo, f"stock/{item}/issue", {"qty": "1", "party": "x"}).status_code == 403
    # A closed store takes no movements.
    acx.client.patch(f"{INV}/stores/{site.store}", json={"active": False}, headers=b.admin)
    r = site.post(site.manager, f"stock/{item}/issue", {"qty": "1", "party": "Civil"})
    assert r.status_code == 409


def test_receipts_from_other_modules_count_once_and_the_stock_guard_reads_them(
    site: Site,
) -> None:
    from decimal import Decimal

    from app.core.db import tenant_session
    from app.core.principal import OrgKind
    from app.modules.inventory.public import availability, receive

    add_cement(site)
    other_pid = project(site.acx, site.b)
    halol = site.add_store("Halol store", pid=other_pid)["id"]
    with tenant_session(org_id=site.b.org_id, org_kind=OrgKind.BUYER) as db:
        args = dict(
            org_id=site.b.org_id,
            store_id=uuid.UUID(halol),
            item_code="cem-opc53",
            description="OPC 53 cement",
            uom="Bag",
            qty=Decimal(300),
            rate_paise=390_00,
            source_module="grn",
            source_event_id="GRN-0001:line:1",
            reference="GRN-0001",
        )
        assert receive(db, **args) is True
        assert receive(db, **args) is False  # the same receipt again changes nothing
        a = availability(db, "CEM-OPC53", uuid.UUID(site.pid))
    assert a.own_qty == Decimal(500) and a.uom == "Bag"
    [(store_id, name, spare)] = a.elsewhere
    assert (str(store_id), name, spare) == (halol, "Halol store", Decimal(300))
    [row] = site.get(site.b.admin, "stock", store_id=halol).json()
    assert (row["qty"], row["rate_paise"]) == ("300.000", 390_00)


# -- step 3: assets and depreciation -----------------------------------------------------


def crane(site: Site, h: dict[str, str] | None = None, **over: Any) -> Any:
    from datetime import date, timedelta

    body = {
        "name": "Tower crane 8T, 40 m jib",
        "asset_class": "Construction Equipment",
        "project_id": site.pid,
        "store_id": site.store,
        "purchase_date": (date.today() - timedelta(days=730)).isoformat(),
        "cost_paise": 1_85_00_000_00,
        "vendor_name": "Crane Co",
        "serial_no": f"SN{uuid.uuid4().hex[:6]}",
        **over,
    }
    return site.post(h or site.manager, "assets", body)


def test_an_asset_depreciates_by_the_projects_policy(site: Site) -> None:
    r = crane(site)
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["asset_no"].startswith("AST-EPC") and a["asset_no"].endswith("-01")
    # EPC: straight line, 9 years for construction equipment, 5 % residual.
    assert (a["policy"], a["effective_method"], a["effective_life_years"]) == (
        "EPC contract",
        "SLM",
        9,
    )
    assert a["rate_pct"] == round(95 / 9, 2)
    yearly = 1_85_00_000_00 * 0.95 / 9
    assert abs(a["accumulated_paise"] - yearly * 730 / 365.25) < 2
    assert a["book_value_paise"] == 1_85_00_000_00 - a["accumulated_paise"]
    assert (
        a["schedule"][0]["opening_paise"] == 1_85_00_000_00 and a["history"][0]["kind"] == "added"
    )
    # An asset-specific method overrides the policy.
    wdv = crane(site, method="WDV", life_years=10).json()
    assert (wdv["effective_method"], wdv["override"]) == ("WDV", True)
    dup = crane(site, serial_no=a["serial_no"])
    assert dup.status_code == 409  # one serial number in the register
    assert crane(site, purchase_date="2099-01-01").status_code == 409
    assert crane(site, asset_class="Spaceship").status_code == 409
    p = site.get(site.manager, "asset-policies").json()
    assert p["by_business_model"]["manufacturing_capex"]["method"] == "WDV"


def test_status_transfer_and_disposal_with_profit_or_loss(site: Site) -> None:
    from datetime import date

    a = crane(site).json()
    r = site.post(site.manager, f"assets/{a['id']}/status", {"status": "idle"})
    assert r.json()["status"] == "idle"
    assert site.get(site.manager, "assets", status="idle").json()[0]["id"] == a["id"]
    # Transfer to a manufacturing project: its WDV policy now applies, from the same date.
    acx, b = site.acx, site.b
    r = acx.client.post(
        f"{API}/projects",
        json={
            "code": f"MFG-{uuid.uuid4().hex[:5]}",
            "name": "Halol line",
            "business_model": "manufacturing_capex",
        },
        headers=b.admin,
    )
    mfg = r.json()["id"]
    same = site.post(
        b.admin, f"assets/{a['id']}/transfer", {"project_id": site.pid, "store_id": site.store}
    )
    assert same.status_code == 409
    r = site.post(
        b.admin, f"assets/{a['id']}/transfer", {"project_id": mfg, "custodian": "Plant dept"}
    )
    assert r.status_code == 200, r.text
    moved = r.json()
    assert (moved["effective_method"], moved["effective_life_years"], moved["custodian"]) == (
        "WDV",
        15,
        "Plant dept",
    )
    assert moved["purchase_date"] == a["purchase_date"]
    # The store manager no longer sees it: it left their store.
    assert site.get(site.manager, f"assets/{a['id']}").status_code == 404
    # Dispose: profit or loss against the book value on that date.
    bad = site.post(
        b.admin, f"assets/{a['id']}/dispose", {"disposed_on": "2000-01-01", "sale_value_paise": 0}
    )
    assert bad.status_code == 409
    r = site.post(
        b.admin,
        f"assets/{a['id']}/dispose",
        {"disposed_on": date.today().isoformat(), "sale_value_paise": 1_00_00_000_00},
    )
    d = r.json()
    assert d["status"] == "disposed"
    assert d["profit_or_loss_paise"] == 1_00_00_000_00 - d["book_value_paise"]
    again = site.post(b.admin, f"assets/{a['id']}/status", {"status": "in_use"})
    assert again.status_code == 409
    assert site.get(b.admin, "assets", status="in_service").json() == []
    kinds = [e["kind"] for e in site.get(b.admin, f"assets/{a['id']}").json()["history"]]
    assert kinds == ["disposed", "transferred", "status", "added"]


def test_who_may_edit_assets(site: Site) -> None:
    acx, b = site.acx, site.b
    _, ceo = acx.member(b, "ceo")
    assert crane(site, ceo).status_code == 403
    eic_id, eic = acx.member(b, "engineer_in_charge")  # moves stock, not assets
    site.assign(site.pid, eic_id, "engineer_in_charge")
    assert crane(site, eic).status_code == 403
    pm_id, pm = acx.member(b, "project_manager")
    site.assign(site.pid, pm_id, "project_manager")
    assert crane(site, pm, store_id=None).status_code == 201
    # A store manager adds assets only to their own store.
    assert crane(site, store_id=None).status_code == 409
    yard = site.add_store("Yard")["id"]
    assert crane(site, store_id=yard).status_code == 404
    # The asset with no site is not in the store manager's view; the PM sees both.
    assert len(site.get(pm, "assets").json()) == 1
    assert site.get(site.manager, "assets").json() == []


# -- step 4: reusable material -----------------------------------------------------------


def scaffolding(site: Site, h: dict[str, str] | None = None, **over: Any) -> Any:
    body = {
        "name": "Cuplock scaffolding sets (3 m)",
        "project_id": site.pid,
        "store_id": site.store,
        "qty": "900",
        "uom": "Set",
        "unit_cost_paise": 6_400_00,
        "max_uses": 60,
        **over,
    }
    return site.post(h or site.manager, "reusable", body)


def test_a_reuse_cycle_amortises_and_damage_is_written_off(site: Site) -> None:
    r = scaffolding(site)
    assert r.status_code == 201, r.text
    lot = r.json()
    assert lot["lot_no"].startswith("RM-EPC")
    assert (lot["gross_paise"], lot["book_value_paise"], lot["cycles_left"]) == (
        900 * 6_400_00,
        900 * 6_400_00,
        60,
    )
    # Per cycle: 6,400 x 95 % / 60 = Rs 101.33 a set.
    assert lot["per_cycle_paise"] == "10133.33"
    r = site.post(site.manager, f"reusable/{lot['id']}/cycle", {"cycles": 1, "damaged_qty": "10"})
    c = r.json()
    assert c["amortised_now_paise"] == 9_120_000  # 900 sets x Rs 101.33
    assert c["written_off_paise"] == 6_298_667  # 10 x (6,400 - 101.33)
    assert (c["qty"], c["uses"], c["cycles_left"]) == ("890.000", 1, 59)
    assert c["book_value_paise"] == 560_581_333
    too_many = site.post(site.manager, f"reusable/{lot['id']}/cycle", {"damaged_qty": "891"})
    assert too_many.status_code == 409
    # Using up every planned cycle marks the lot fully amortised.
    done = site.post(site.manager, f"reusable/{lot['id']}/cycle", {"cycles": 59}).json()
    assert (done["status"], done["book_value_paise"]) == (
        "fully_amortised",
        890 * 6_400_00 * 5 // 100,
    )


def test_a_transfer_carries_the_cycles_and_joins_a_matching_lot(site: Site) -> None:
    acx, b = site.acx, site.b
    lot = scaffolding(site).json()["id"]
    site.post(site.manager, f"reusable/{lot}/cycle", {"cycles": 4})
    other = project(acx, b)
    over = site.post(b.admin, f"reusable/{lot}/transfer", {"project_id": other, "qty": "901"})
    assert over.status_code == 409
    same = site.post(
        b.admin,
        f"reusable/{lot}/transfer",
        {"project_id": site.pid, "store_id": site.store, "qty": "1"},
    )
    assert same.status_code == 409
    r = site.post(b.admin, f"reusable/{lot}/transfer", {"project_id": other, "qty": "300"})
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["from"]["qty"] == "600.000" and (t["to"]["qty"], t["to"]["uses"]) == ("300.000", 4)
    # More cycles at the source, then a second transfer joins the lot already there.
    site.post(site.manager, f"reusable/{lot}/cycle", {"cycles": 4})  # source now at 8
    r = site.post(b.admin, f"reusable/{lot}/transfer", {"project_id": other, "qty": "100"})
    joined = r.json()["to"]
    assert joined["id"] == t["to"]["id"]
    assert (joined["qty"], joined["uses"]) == ("400.000", 5)  # (4 x 300 + 8 x 100) / 400
    # Moving everything leaves nothing behind in the list.
    site.post(b.admin, f"reusable/{lot}/transfer", {"project_id": other, "qty": "500"})
    assert [x["qty"] for x in site.get(b.admin, "reusable", project_id=site.pid).json()] == []
    kinds = [e["kind"] for e in site.get(b.admin, f"reusable/{lot}").json()["history"]]
    assert kinds == [
        "transferred_out",
        "transferred_out",
        "cycle",
        "transferred_out",
        "cycle",
        "added",
    ]


def test_who_may_handle_reusable_material(site: Site) -> None:
    acx, b = site.acx, site.b
    _, ceo = acx.member(b, "ceo")
    assert scaffolding(site, ceo).status_code == 403
    lot = scaffolding(site).json()["id"]
    assert site.get(ceo, "reusable").status_code == 200
    _, stranger = acx.member(b, "store_manager")
    assert site.get(stranger, f"reusable/{lot}").status_code == 404
    assert scaffolding(site, qty="0").status_code == 422
    # Recording a use-cycle is a stock movement (prototype: move-stock right), so the
    # Engineer-in-charge may record one but may not add a lot; the CEO does neither.
    eic_id, eic = acx.member(b, "engineer_in_charge")
    site.assign(site.pid, eic_id, "engineer_in_charge")
    assert scaffolding(site, eic).status_code == 403
    assert site.post(eic, f"reusable/{lot}/cycle", {"cycles": 1}).status_code == 200
    assert site.post(ceo, f"reusable/{lot}/cycle", {"cycles": 1}).status_code == 403


# -- step 5: overview, reports, bulk upload ----------------------------------------------


def code_of(site: Site, pid: str | None = None) -> str:
    r = site.acx.client.get(f"{API}/projects/{pid or site.pid}", headers=site.b.admin)
    return str(r.json()["code"])


def test_the_overview_adds_up_stock_assets_and_reusable_material(site: Site) -> None:
    add_cement(site)
    site.post(
        site.manager,
        "stock",
        {"store_id": site.store, "description": "Helmets", "rate_paise": 185_00, "min_qty": "60"},
    )
    a = crane(site).json()
    lot = scaffolding(site).json()
    o = site.get(site.manager, "overview").json()
    k = o["kpis"]
    assert k["stock_value_paise"] == 500 * 380_00
    assert (k["store_lines"], k["low_or_out_of_stock"]) == (2, 1)
    assert k["assets_gross_paise"] == a["cost_paise"]
    assert k["assets_book_value_paise"] == a["book_value_paise"]
    assert k["reusable_cost_paise"] == lot["gross_paise"] and k["reusable_lots"] == 1
    assert k["possible_over_procurement"] == 0  # no open requisition for these items
    assert k["stock_movements_30d"] == 1  # the cement's opening stock
    [row] = o["by_project"]
    assert row["project_code"] == code_of(site)
    [need] = o["needs_attention"]
    assert need["description"] == "Helmets"
    assert len(o["depreciation_outlook"]["years"]) == 6
    # Another store's manager sees none of it.
    _, stranger = site.acx.member(site.b, "store_manager")
    assert site.get(stranger, "overview").json()["kpis"]["stock_value_paise"] == 0


def test_reports_follow_the_prototype(site: Site) -> None:
    add_cement(site)
    site.post(
        site.manager,
        "stock",
        {"store_id": site.store, "description": "Helmets", "rate_paise": 185_00, "min_qty": "60"},
    )
    crane(site)
    scaffolding(site)
    assert set(site.get(site.manager, "reports").json()) == {
        "stock",
        "low",
        "ledger",
        "assets",
        "depsch",
        "reuse",
        "guard",
    }
    stock_rows = site.get(site.manager, "reports/stock").json()["rows"]
    assert {r["days_since_move"] for r in stock_rows} == {0, None}
    [low] = site.get(site.manager, "reports/low").json()["rows"]
    # Re-order up to twice the minimum: 120 helmets at Rs 185.
    assert (low["shortfall_qty"], low["reorder_value_paise"]) == ("120.000", 120 * 185_00)
    assert len(site.get(site.manager, "reports/ledger").json()["rows"]) == 1
    assert len(site.get(site.manager, "reports/assets").json()["rows"]) == 1
    dep = site.get(site.manager, "reports/depsch").json()
    assert dep["rows"][0]["policy"].startswith("EPC contract")
    assert len(site.get(site.manager, "reports/reuse").json()["rows"]) == 1
    assert site.get(site.manager, "reports/guard").json()["rows"] == []
    assert site.get(site.manager, "reports/other").status_code == 422


def test_without_a_source_of_requisitions_the_check_says_not_available(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.inventory import demand

    monkeypatch.setattr(demand, "_source", None)
    guard = site.get(site.manager, "reports/guard").json()
    assert guard["rows"] is None and "requisitions" in guard["note"].lower()
    kpis = site.get(site.manager, "overview").json()["kpis"]
    assert kpis["possible_over_procurement"] is None  # "not available", never a false zero


def upload(site: Site, h: dict[str, str], kind: str, csv: str, confirm: bool = False) -> Any:
    return site.acx.client.post(
        f"{INV}/bulk/{kind}",
        files={"file": (f"{kind}.csv", csv.encode(), "text/csv")},
        data={"confirm": "true" if confirm else "false"},
        headers=h,
    )


def test_bulk_upload_of_stock_checks_rows_then_imports_the_good_ones(site: Site) -> None:
    add_cement(site)
    code = code_of(site)
    csv = (
        "Project,Store,Item Code,Description,UoM,HSN,Rate,Min Level,Opening Qty\n"
        f"{code},Main store,,Safety shoes,Pair,6403,640,20,60\n"
        f"{code},,CEM-OPC53,OPC 53 cement,Bag,2523,400,,100\n"
        f"{code},Nowhere,,Gloves,Pair,,50,,10\n"
        "XYZ-1,Main store,,Gloves,Pair,,50,,10\n"
        f"{code},Main store,,Rope,Mtr,,,,10\n"
    )
    r = upload(site, site.manager, "stock", csv)
    assert r.status_code == 200, r.text
    p = r.json()
    assert (p["rows_read"], p["valid"], p["saved"]) == (5, 2, False), p
    assert [x["row"] for x in p["rejected"]] == [4, 5, 6]
    assert "Unknown site" in p["rejected"][0]["error"]
    assert site.get(site.manager, "stock").json()[0]["qty"] == "500.000"  # nothing saved yet
    r = upload(site, site.manager, "stock", csv, confirm=True)
    assert r.status_code == 200, r.text
    assert (r.json()["added"], r.json()["updated"]) == (1, 1)
    items = {i["description"]: i for i in site.get(site.manager, "stock").json()}
    assert items["Safety shoes"]["qty"] == "60.000"
    assert items["Safety shoes"]["item_code"] == "CON-101"
    assert items["OPC 53 cement"]["qty"] == "600.000"  # 500 + 100 uploaded
    # The CEO may not upload stock; the Store In-charge neither.
    _, ceo = site.acx.member(site.b, "ceo")
    assert upload(site, ceo, "stock", csv).status_code == 403
    assert upload(site, site.incharge, "stock", csv).status_code == 403


def test_bulk_upload_of_assets_and_reusable_lots(site: Site) -> None:
    code = code_of(site)
    assets_csv = (
        "Project,Site,Asset Name,Class,Purchase Date,Purchase Value,Custodian,Serial No,"
        "HSN,Method\n"
        f'{code},Main store,Plate compactor,Construction,10/05/2025,"1,85,000",Civil,PC-1,8430,\n'
    )
    assets_csv += (
        f"{code},Main store,DG set,Plant & Machinery,2099-01-01,500000,,,,\n"
        f"{code},Main store,Laptop,Computers & IT,2025-04-01,90000,,PC-1,,\n"
        f"{code},Main store,Pump,Plant & Machinery,2025-04-01,90000,,,,XYZ\n"
    )
    r = upload(site, site.manager, "assets", assets_csv, confirm=True)
    assert r.status_code == 200, r.text
    res = r.json()
    assert (res["added"], [x["error"] for x in res["rejected"]]) == (
        1,
        [
            "Purchase date is in the future",
            "Serial no. already in register",
            "Method must be SLM or WDV",
        ],
    )
    [a] = site.get(site.manager, "assets").json()
    assert (a["asset_class"], a["cost_paise"], a["purchase_date"]) == (
        "Construction Equipment",
        1_85_000_00,
        "2025-05-10",
    )
    reuse_csv = (
        "Project,Site,Material,UoM,Quantity,Unit Cost,Planned Cycles,Cycles Used\n"
        f"{code},Main store,Steel props,Nos,350,780,100,40\n"
        f"{code},Main store,Shuttering,Sqm,100,900,10,12\n"
    )
    r = upload(site, site.manager, "reuse", reuse_csv, confirm=True)
    assert r.json()["added"] == 1
    assert r.json()["rejected"][0]["error"] == "Cycles used exceeds planned cycles"
    [lot] = site.get(site.manager, "reusable").json()
    assert (lot["uses"], lot["cycles_left"]) == (40, 60)
    # Assets and reusable lots need the edit-assets right; an empty file is refused.
    eic_id, eic = site.acx.member(site.b, "engineer_in_charge")
    site.assign(site.pid, eic_id, "engineer_in_charge")
    assert upload(site, eic, "assets", assets_csv).status_code == 403
    bad = upload(site, site.manager, "reuse", "Project\n", confirm=True)
    assert bad.status_code == 409
    t = site.get(site.manager, "bulk/stock/template").json()
    assert t["csv"].startswith("Project,Store,Item Code")


def test_low_and_out_of_stock_lines_remind_their_store_manager_and_officers(site: Site) -> None:
    from app.core.db import tenant_session
    from app.core.principal import OrgKind
    from app.modules.inventory.reminders import _reminders
    from app.modules.inventory.stock import today
    from app.platform.notifications.public import ScanContext

    add_cement(site)  # 500 bags, minimum 100: fine
    site.post(
        site.manager,
        "stock",
        {"store_id": site.store, "description": "Helmets", "rate_paise": 185_00, "min_qty": "60"},
    )  # nothing on hand: out of stock
    site.post(
        site.manager,
        "stock",
        {
            "store_id": site.store,
            "description": "Gloves",
            "rate_paise": 50_00,
            "min_qty": "100",
            "opening_qty": "40",
        },
    )  # under minimum: low
    yard = site.add_store("Yard")["id"]  # no Store Manager named
    site.post(
        site.b.admin,
        "stock",
        {"store_id": yard, "description": "Rope", "rate_paise": 10_00, "min_qty": "5"},
    )
    ctx = ScanContext(
        org_id=site.b.org_id, today=today(), lead_days={}, kinds=frozenset({"low_stock"})
    )
    with tenant_session(org_id=site.b.org_id, org_kind=OrgKind.BUYER) as db:
        got = {e.message.split(" at ")[0]: e for e in _reminders(db, ctx)}
    assert set(got) == {"Helmets", "Gloves", "Rope"}
    assert (got["Helmets"].priority, got["Gloves"].priority) == ("high", "medium")
    assert "40 Nos on hand vs minimum 100" in got["Gloves"].message
    assert "Raise a requisition or transfer" in got["Gloves"].message
    assert {(r.kind, r.id) for r in got["Gloves"].recipients} == {
        ("user", str(site.manager_id)),  # the store's own manager (BR-404)
        ("role", "procurement_officer"),
    }
    assert ("role", "store_manager") in {(r.kind, r.id) for r in got["Rope"].recipients}
    assert got["Gloves"].channels == ("inapp",)
    # A closed store reminds nobody.
    site.acx.client.patch(f"{INV}/stores/{yard}", json={"active": False}, headers=site.b.admin)
    with tenant_session(org_id=site.b.org_id, org_kind=OrgKind.BUYER) as db:
        assert "Rope" not in {e.message.split(" at ")[0] for e in _reminders(db, ctx)}
