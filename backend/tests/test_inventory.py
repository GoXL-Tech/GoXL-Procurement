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
    assert [(m["kind"], m["qty"], m["balance_after"]) for m in ledger][0] == (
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
    [row] = [x for x in site.get(site.b.admin, "stock", store_id=halol).json()]
    assert (row["qty"], row["rate_paise"]) == ("300.000", 390_00)
