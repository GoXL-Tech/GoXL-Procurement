"""Inventory's over-procurement check (prototype `Inv.overProc`): an open requisition for
an item already in stock is flagged until a purchase order is raised for it."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from app.core.db import tenant_session
from app.core.events import publish
from app.core.principal import OrgKind
from app.platform.relay.public import drain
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


def _call_off(acx: Acx, ready: Any) -> None:
    """The event exactly as `bulk_orders` publishes it, delivered to Purchase Orders."""
    org_id = ready.buyer.org_id
    payload = {
        "call_off_id": str(uuid.uuid4()),
        "call_off_number": "CO-2026-0001",
        "bulk_order_number": "BPO-2026-0001",
        "vendor_org_id": str(ready.vendor.org_id),
        "project_id": ready.project_id,
        "project_line_id": None,
        "item_id": ready.item_id,
        "description": "OPC 53 cement",
        "uom": "bag",
        "quantity": "100.000",
        "rate_paise": 41_000,
        "freight_paise": 0,
        "gst_bp": 2800,
        "advance_bp": 0,
        "credit_days": 30,
        "required_by": (dt.date.today() + dt.timedelta(days=12)).isoformat(),
        "released_by": str(ready.buyer.admin_id),
    }
    with tenant_session(org_id=org_id, org_kind=OrgKind.BUYER) as db:
        publish(
            db,
            org_id=org_id,
            module="bulk_orders",
            event_type="bulk_orders.call_off_released",
            version=1,
            payload=payload,
        )
    drain()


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

    # A bulk-order call-off raises an order too, but from no RFQ and so for no requisition:
    # the check still runs and this requisition is still open.
    _call_off(acx, ready)
    orders = acx.client.get(f"{API}/purchase-orders", headers=b.admin).json()
    assert [o["rfq_id"] for o in orders] == [None]
    assert [r["requisition_id"] for r in guard()] == [ready.requisition_id]

    # Once the order is approved and issued the requisition is no longer open.
    po.q.decide(po.award["approval_id"])
    assert guard() == []
