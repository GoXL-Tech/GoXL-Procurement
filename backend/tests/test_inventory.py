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
