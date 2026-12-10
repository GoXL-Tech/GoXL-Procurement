"""Inventory's over-procurement check (prototype `Inv.overProc`): an open requisition for
an item already in stock is flagged until a purchase order is raised for it."""

from __future__ import annotations

from typing import Any

from tests.access_harness import Acx
from tests.test_purchase_orders import Ordered
from tests.test_service_orders import licence

API = "/api/v1"


def _stock(acx: Acx, h: dict[str, str], store: str, item_id: str, qty: str, **over: Any) -> None:
    body = {"store_id": store, "material_item_id": item_id, "rate_paise": 380_00}
    r = acx.client.post(
        f"{API}/inventory/stock", json={**body, "opening_qty": qty, **over}, headers=h
    )
    assert r.status_code == 201, r.text


def test_an_open_requisition_with_stock_is_flagged_until_it_is_ordered(acx: Acx) -> None:
    po = Ordered(acx, approve=False)  # requisition approved and awarded, no order yet
    ready, b = po.ready, po.ready.buyer
    licence(b, "receiving.core", "inventory.core")

    def store(pid: str, name: str) -> str:
        body = {"project_id": pid, "name": name, "kind": "Site store"}
        r = acx.client.post(f"{API}/inventory/stores", json=body, headers=b.admin)
        assert r.status_code == 201, r.text
        return str(r.json()["id"])

    def guard() -> list[dict[str, Any]]:
        r = acx.client.get(f"{API}/inventory/reports/guard", headers=b.admin)
        assert r.status_code == 200, r.text
        return list(r.json()["rows"])

    assert guard() == []  # nothing in stock yet
    _stock(acx, b.admin, store(ready.project_id, "Dahej main store"), ready.item_id, "500")
    [row] = guard()
    assert row["requisition_id"] == ready.requisition_id
    assert (row["required_qty"], row["own_qty"]) == ("4000.000", "500.000")
    assert row["covered"] is False and row["assessment"] == "Partly covered - reduce quantity"
    assert row["elsewhere"] == []
    kpis = acx.client.get(f"{API}/inventory/overview", headers=b.admin).json()["kpis"]
    assert kpis["possible_over_procurement"] == 1

    # Once the order is approved and issued the requisition is no longer open.
    po.q.decide(po.award["approval_id"])
    assert guard() == []
