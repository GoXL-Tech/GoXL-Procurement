"""Service orders joined to the rest of the suite: Ayush's projects and Savitri's
awarded-quantity ledger (Service Master's "Awarded" column in the prototype)."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from tests.access_harness import Acx, Buyer
from tests.test_service_orders import API, approve_all, order_body, post, released, setup


def project(acx: Acx, b: Buyer, status: str = "active") -> str:
    r = acx.client.post(
        f"{API}/projects",
        json={
            "code": f"EPC-{uuid.uuid4().hex[:6].upper()}",
            "name": "Dahej Utilities",
            "business_model": "epc",
            "state": "Gujarat",
        },
        headers=b.admin,
    )
    assert r.status_code == 201, r.text
    pid = str(r.json()["id"])
    acx.client.put(
        f"{API}/projects/{pid}/departments",
        json={"departments": [{"name": "Civil", "capex_share_bp": 10000}]},
        headers=b.admin,
    )
    for step in ("active", "closed") if status == "closed" else ("active",):
        r = acx.client.post(f"{API}/projects/{pid}/status", json={"status": step}, headers=b.admin)
        assert r.status_code in (200, 204), r.text
    return pid


def on_project(acx: Acx, b: Buyer, pid: str, item: str) -> None:
    r = acx.client.put(
        f"{API}/services/projects/{pid}/items/{item}",
        json={"tender_rate_paise": 45000, "approved_qty": "500"},
        headers=b.admin,
    )
    assert r.status_code in (200, 201), r.text


def awarded(acx: Acx, b: Buyer, pid: str, item: str) -> Any:
    return acx.client.get(f"{API}/services/projects/{pid}/items/{item}/quantities", headers=b.admin)


def test_releasing_an_order_counts_as_awarded_on_the_project(acx: Acx) -> None:
    b, v, team = setup(acx)
    shut, paint = team["items"]
    pid = project(acx, b)
    on_project(acx, b, pid, shut)  # painting is not on this project's list
    o = released(acx, b, v, team, project_id=pid)
    assert o["status"] == "released"

    got = awarded(acx, b, pid, shut).json()
    assert Decimal(got["totals"]["awarded"]) == Decimal("100")
    assert Decimal(got["totals"]["net_awarded"]) == Decimal("100")
    [move] = got["movements"]
    assert move["source_module"] == "service_orders"
    assert move["source_event_id"] == f"service_order:{o['id']}:line:1"
    # A service that is not on the project's list counts nowhere.
    assert awarded(acx, b, pid, paint).status_code == 404

    # A second order adds to it.
    released(acx, b, v, team, project_id=pid)
    assert Decimal(awarded(acx, b, pid, shut).json()["totals"]["awarded"]) == Decimal("200")


def test_only_a_released_order_is_awarded(acx: Acx) -> None:
    b, v, team = setup(acx)
    shut = team["items"][0]
    pid = project(acx, b)
    on_project(acx, b, pid, shut)
    draft = post(acx, team["officer"], "", **order_body(v, team["items"], project_id=pid)).json()
    r = post(acx, team["officer"], f"/{draft['id']}/submit")
    if r.json()["status"] == "pending_approval":
        approve_all(acx, b, r.json()["approval_request_id"])
    assert Decimal(awarded(acx, b, pid, shut).json()["totals"]["awarded"]) == 0
    post(acx, team["officer"], f"/{draft['id']}/cancel", reason="Scope dropped")
    assert Decimal(awarded(acx, b, pid, shut).json()["totals"]["awarded"]) == 0


def test_an_order_without_a_project_counts_nowhere(acx: Acx) -> None:
    b, v, team = setup(acx)
    shut = team["items"][0]
    pid = project(acx, b)
    on_project(acx, b, pid, shut)
    released(acx, b, v, team)
    assert Decimal(awarded(acx, b, pid, shut).json()["totals"]["awarded"]) == 0


def test_an_order_names_only_a_real_open_project_of_the_company(acx: Acx) -> None:
    b, v, team = setup(acx)
    body = order_body(v, team["items"])
    r = post(acx, team["officer"], "", **{**body, "project_id": str(uuid.uuid4())})
    assert r.status_code == 422 and "unknown project" in r.json()["detail"]
    closed = project(acx, b, status="closed")
    r = post(acx, team["officer"], "", **{**body, "project_id": closed})
    assert r.status_code == 422 and "closed" in r.json()["detail"]
    other, _, _ = setup(acx)  # another company's project is invisible here
    r = post(acx, team["officer"], "", **{**body, "project_id": project(acx, other)})
    assert r.status_code == 422

    draft = post(acx, team["officer"], "", **body).json()
    r = acx.client.patch(
        f"{API}/service-orders/{draft['id']}",
        json={"project_id": str(uuid.uuid4())},
        headers=team["officer"],
    )
    assert r.status_code == 422
    good = project(acx, b)
    r = acx.client.patch(
        f"{API}/service-orders/{draft['id']}", json={"project_id": good}, headers=team["officer"]
    )
    assert r.status_code == 200 and r.json()["project_id"] == good
