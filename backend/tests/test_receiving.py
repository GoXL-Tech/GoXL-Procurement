"""Receive Material: the vendor's challan, the goods receipt (GRN) against it, stock going
up by the accepted quantity, and the engineering in-charge confirming the receipt.

Each test raises a real purchase order (OPC 53 cement, 4000 bags) the way the suite does,
then opens a store on that order's project.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest

from app.platform.relay.public import drain, on, unsubscribe
from tests.access_harness import Acx
from tests.test_purchase_orders import Ordered
from tests.test_service_orders import licence

API = "/api/v1"
RCV = f"{API}/receiving"


class Receiving:
    """A live purchase order, a store on its project with its manager and in-charge."""

    def __init__(self, acx: Acx) -> None:
        self.acx = acx
        self.po = Ordered(acx)
        self.b = self.po.ready.buyer
        self.h = self.po.h
        licence(self.b, "receiving.core", "inventory.core")
        self.order = self.po.only()
        self.po_id = self.order["id"]
        self.pid = self.po.ready.project_id
        self.manager_id, self.manager = acx.member(self.b, "store_manager")
        self.incharge_id, self.incharge = acx.member(self.b, "store_in_charge")
        self.store = self.add_store(
            "Dahej main store",
            manager_user_id=str(self.manager_id),
            in_charge_user_id=str(self.incharge_id),
        )

    def add_store(self, name: str, **over: Any) -> str:
        body = {"project_id": self.pid, "name": name, "kind": "Site store", **over}
        r = self.acx.client.post(f"{API}/inventory/stores", json=body, headers=self.b.admin)
        assert r.status_code == 201, r.text
        return str(r.json()["id"])

    def get(self, path: str, h: dict[str, str] | None = None, **params: Any) -> Any:
        return self.acx.client.get(f"{RCV}/{path}", params=params, headers=h or self.h)

    def challan(self, no: str, qty: str, h: dict[str, str] | None = None, **over: Any) -> Any:
        form = {
            "challan_no": no,
            "challan_date": date.today().isoformat(),
            "qty": qty,
            "store_id": over.pop("store_id", self.store),
            "vehicle_no": "GJ06AB1234",
            **over,
        }
        return self.acx.client.post(
            f"{RCV}/orders/{self.po_id}/challans",
            data=form,
            files={"file": ("challan.pdf", b"%PDF-1.4 challan", "application/pdf")},
            headers=h or self.manager,
        )

    def grn(self, challan_id: str, h: dict[str, str] | None = None, **body: Any) -> Any:
        return self.acx.client.post(
            f"{RCV}/challans/{challan_id}/grn", json=body, headers=h or self.manager
        )

    def stock(self) -> list[dict[str, Any]]:
        r = self.acx.client.get(
            f"{API}/inventory/stock", params={"store_id": self.store}, headers=self.b.admin
        )
        assert r.status_code == 200, r.text
        return list(r.json())


@pytest.fixture
def rcv(acx: Acx) -> Receiving:
    return Receiving(acx)


def test_an_issued_order_is_an_expected_delivery_for_its_store(rcv: Receiving) -> None:
    r = rcv.get("deliveries", rcv.manager)
    assert r.status_code == 200, r.text
    [row] = [d for d in r.json() if d["po_id"] == rcv.po_id]
    assert (row["ordered"], row["received"], row["pending"]) == ("4000.000", "0", "4000.000")
    assert row["po_number"] == rcv.order["number"] and row["vendor_name"]
    assert [s["id"] for s in row["stores"]] == [rcv.store]
    assert row["challans_uploaded"] == 0


def test_challan_rules_duplicate_number_and_quantity_above_pending(rcv: Receiving) -> None:
    first = rcv.challan("CH-101", "1000")
    assert first.status_code == 201, first.text
    assert first.json()["document_id"] and first.json()["grn_id"] is None
    # BR-403: the same challan number for the same order is refused, whatever its case
    assert rcv.challan(" ch-101 ", "500").status_code == 409
    assert rcv.challan("CH-102", "4000.5").status_code == 422
    assert rcv.challan("CH-103", "0").status_code == 422
    future = (date.today() + timedelta(days=2)).isoformat()
    assert rcv.challan("CH-104", "10", challan_date=future).status_code == 422
    listed = rcv.get(f"orders/{rcv.po_id}/challans", rcv.manager).json()
    assert [c["challan_no"] for c in listed] == ["CH-101"]


def test_grn_adds_only_the_accepted_quantity_to_stock_once(rcv: Receiving) -> None:
    challan = rcv.challan("CH-201", "1000").json()
    bad = rcv.grn(challan["id"], qty_received="1000", qty_rejected="1001")
    assert bad.status_code == 422
    r = rcv.grn(
        challan["id"],
        qty_received="1000",
        qty_rejected="50",
        quality="passed_with_remarks",
        remarks="50 bags torn",
    )
    assert r.status_code == 201, r.text
    g = r.json()
    assert (g["qty_received"], g["qty_rejected"], g["qty_accepted"]) == (
        "1000.000",
        "50.000",
        "950.000",
    )
    assert g["number"].startswith(f"GRN-{date.today().year}-") and not g["confirmed"]
    # one GRN per challan
    assert rcv.grn(challan["id"], qty_received="10").status_code == 409

    [row] = rcv.stock()
    assert row["qty"] == "950.000" and row["rate_paise"] == 40_000

    # the 50 rejected bags are still owed by the vendor
    [d] = [x for x in rcv.get("deliveries", rcv.manager).json() if x["po_id"] == rcv.po_id]
    assert (d["received"], d["pending"]) == ("950.000", "3050.000")

    # nothing above the pending quantity can be received on a later challan
    later = rcv.challan("CH-202", "3050").json()
    assert rcv.grn(later["id"], qty_received="3051").status_code == 422


def test_grn_is_published_for_the_three_way_match(rcv: Receiving) -> None:
    seen: list[dict[str, Any]] = []

    @on("receiving.grn_recorded", version=1, consumer="test_receiving_listener")
    def _listen(db: Any, event: Any) -> None:
        seen.append(dict(event.payload))

    try:
        challan = rcv.challan("CH-301", "200").json()
        g = rcv.grn(challan["id"], qty_received="200").json()
        drain()
    finally:
        unsubscribe("receiving.grn_recorded", 1, "test_receiving_listener")
    [p] = [x for x in seen if x["grn_id"] == g["id"]]
    assert p["po_id"] == rcv.po_id and p["qty_accepted"] == "200.000"
    assert p["vendor_org_id"] == rcv.order["vendor_org_id"]


def test_store_people_see_only_their_own_stores(rcv: Receiving, acx: Acx) -> None:
    other_id, other = acx.member(rcv.b, "store_in_charge")
    rcv.add_store("Halol yard", in_charge_user_id=str(other_id))
    challan = rcv.challan("CH-401", "100").json()
    g = rcv.grn(challan["id"], qty_received="100").json()

    # the other in-charge sees the order (one of their stores is on the project) ...
    [d] = [x for x in rcv.get("deliveries", other).json() if x["po_id"] == rcv.po_id]
    assert [s["name"] for s in d["stores"]] == ["Halol yard"]
    # ... but not the receipt into somebody else's store, nor can they receive into it
    assert rcv.get(f"grns/{g['id']}", other).status_code == 404
    assert g["id"] not in [x["id"] for x in rcv.get("grns", other).json()]
    assert rcv.challan("CH-402", "5", other).status_code == 422
    assert rcv.get(f"grns/{g['id']}", rcv.incharge).status_code == 200


def test_engineering_in_charge_confirms_the_receipt_once(rcv: Receiving) -> None:
    challan = rcv.challan("CH-501", "100").json()
    g = rcv.grn(challan["id"], qty_received="100").json()
    pm = rcv.po.ready.approver  # the project manager on the project team

    queue = rcv.get("grns", pm, awaiting_confirmation="true").json()
    assert g["id"] in [x["id"] for x in queue]
    assert rcv.get("summary", pm).json()["awaiting_confirmation"] >= 1

    url = f"{RCV}/grns/{g['id']}/confirm"
    assert rcv.acx.client.post(url, json={}, headers=rcv.manager).status_code == 403
    ok = rcv.acx.client.post(url, json={"remarks": "checked at site"}, headers=pm)
    assert ok.status_code == 200, ok.text
    assert ok.json()["confirmed"] and ok.json()["confirm_remarks"] == "checked at site"
    assert rcv.acx.client.post(url, json={}, headers=pm).status_code == 409
    queue = rcv.get("grns", pm, awaiting_confirmation="true").json()
    assert g["id"] not in [x["id"] for x in queue]


def test_a_cancelled_order_takes_no_more_challans(rcv: Receiving) -> None:
    r = rcv.po.cancel(rcv.po_id, reason="Project put on hold")
    assert r.status_code == 200, r.text
    assert rcv.challan("CH-601", "10").status_code == 409
    assert rcv.po_id not in [d["po_id"] for d in rcv.get("deliveries", rcv.manager).json()]


def test_people_without_the_right_are_kept_out(rcv: Receiving, acx: Acx) -> None:
    _, accounts = acx.member(rcv.b, "accounts_finance")
    assert rcv.get("deliveries", accounts).status_code == 403
    assert rcv.challan("CH-701", "10", accounts).status_code == 403


def test_the_project_chooses_who_confirms_the_department_head_or_anyone(
    rcv: Receiving, acx: Acx
) -> None:
    """Founder R-1: the Project Manager (or the Super Admin) chooses per project whether a
    receipt is confirmed by the head of its department or by anyone with the right."""
    pm = rcv.po.ready.approver  # the project manager on the project team
    head_id, head = acx.member(rcv.b, "department_head")
    other_id, other = acx.member(rcv.b, "department_head")
    r = acx.client.put(
        f"{API}/projects/{rcv.pid}/departments",
        json={
            "departments": [
                {"name": "Civil", "head_user_id": str(head_id), "capex_share_bp": 6000},
                {"name": "Electrical", "head_user_id": str(other_id), "capex_share_bp": 4000},
            ]
        },
        headers=rcv.b.admin,
    )
    assert r.status_code == 200, r.text
    civil = next(d["id"] for d in r.json() if d["name"] == "Civil")
    route = f"{RCV}/projects/{rcv.pid}/confirmation"

    got = rcv.get(f"projects/{rcv.pid}/confirmation", pm).json()
    assert (got["mode"], got["you_may_change"]) == ("any_confirmer", True)
    assert {d["name"] for d in got["departments"]} == {"Civil", "Electrical"}
    # a store manager outside the project does not even see it
    assert (
        acx.client.put(route, json={"mode": "department_head"}, headers=rcv.manager).status_code
        == 404
    )
    assert acx.client.put(route, json={"mode": "nobody"}, headers=pm).status_code == 422
    r = acx.client.put(route, json={"mode": "department_head"}, headers=pm)
    assert r.status_code == 200 and r.json()["mode"] == "department_head"

    # Recording now needs the department, one of this project's.
    challan = rcv.challan("CH-901", "100").json()
    assert rcv.grn(challan["id"], qty_received="100").status_code == 422
    stranger = "00000000-0000-0000-0000-000000000001"
    assert rcv.grn(challan["id"], qty_received="100", department_id=stranger).status_code == 422
    g = rcv.grn(challan["id"], qty_received="100", department_id=civil)
    assert g.status_code == 201, g.text
    g = g.json()
    assert g["department_id"] == civil

    # Only the Civil head confirms it; the Project Manager and the other head cannot.
    assert g["id"] not in [
        x["id"] for x in rcv.get("grns", pm, awaiting_confirmation="true").json()
    ]
    assert rcv.get("confirmations", other).json() == []
    mine = rcv.get("confirmations", head).json()
    assert [x["id"] for x in mine] == [g["id"]]
    assert rcv.get("summary", head).json()["awaiting_confirmation"] == 1
    url = f"{RCV}/grns/{g['id']}/confirm"
    assert acx.client.post(url, json={}, headers=pm).status_code == 403
    assert acx.client.post(url, json={}, headers=other).status_code == 404  # not theirs to see
    ok = acx.client.post(url, json={"remarks": "ok"}, headers=head)
    assert ok.status_code == 200 and ok.json()["confirmed_by"] == str(head_id)

    # Back to anyone with the right: the Project Manager confirms again.
    assert (
        acx.client.put(route, json={"mode": "any_confirmer"}, headers=rcv.b.admin).status_code
        == 200
    )
    c2 = rcv.challan("CH-902", "50").json()
    g2 = rcv.grn(c2["id"], qty_received="50").json()
    assert (
        acx.client.post(f"{RCV}/grns/{g2['id']}/confirm", json={}, headers=head).status_code == 404
    )
    assert acx.client.post(f"{RCV}/grns/{g2['id']}/confirm", json={}, headers=pm).status_code == 200
