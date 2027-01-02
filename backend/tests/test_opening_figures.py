"""What a company brings with it: totals from before this system, vendors' earlier records,
the equipment on a service order, and numbers that carry on from the highest in use."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text

from app.core.db import owner_engine, tenant_session
from app.modules.vendors.opening import with_opening
from tests.access_harness import Acx
from tests.conftest import World
from tests.test_capex import API as CAPEX
from tests.test_capex import BOQ, Wizard
from tests.test_requisitions import CAPS
from tests.test_requisitions import Setup as Requisitions
from tests.test_service_orders import API, released, setup

OPENING = {
    "orders": 12,
    "committed_paise": 900_00,
    "received_paise": 500_00,
    "saving_paise": 40_00,
    "by_month": [
        {"month": "2026-08", "committed_paise": 600_00},
        {"month": "2026-07", "committed_paise": 300_00},
    ],
}


def _project(world: World) -> tuple[Wizard, str]:
    w = Wizard(world)
    w.start()
    assert w.paste(BOQ).status_code < 300
    assert w.departments([{"name": "Civil", "capex_share_bp": 10000}]).status_code == 200
    made = w.create()
    assert made.status_code in (200, 201), made.text
    return w, str(made.json()["project_id"])


def test_opening_figures_are_kept_once_per_project_and_must_add_up(world: World) -> None:
    w, project = _project(world)
    url = f"{CAPEX}/projects/{project}/opening"
    put = world.client.put
    first = put(url, json=OPENING, headers=w.headers)
    assert first.status_code == 200, first.text
    assert first.json()["orders"] == 12
    assert [m["month"] for m in first.json()["by_month"]] == ["2026-07", "2026-08"]
    # given again, it replaces
    assert put(url, json={**OPENING, "orders": 13}, headers=w.headers).json()["orders"] == 13
    assert put(url, json={**OPENING, "committed_paise": 1}, headers=w.headers).status_code == 409
    twice = {**OPENING, "by_month": [OPENING["by_month"][0]] * 2, "committed_paise": 1200_00}  # type: ignore[index]
    assert put(url, json=twice, headers=w.headers).status_code == 409


def test_opening_figures_stay_inside_their_company(world: World) -> None:
    w, project = _project(world)
    other, _ = _project(world)
    url = f"{CAPEX}/projects/{project}/opening"
    assert world.client.put(url, json=OPENING, headers=w.headers).status_code == 200
    assert world.client.put(url, json=OPENING, headers=other.headers).status_code in (403, 404)
    with tenant_session(org_id=other.org.id, org_kind=other.org.kind) as db:
        assert db.scalar(text("SELECT count(*) FROM capex_openings")) == 0


def test_a_vendors_earlier_record_stands_until_it_has_its_own() -> None:
    card: dict[str, Any] = {"orders": 1, "score": 40, "on_time_pct": "0"}
    before = {"orders": 9, "price_pct": 90, "delivery_pct": 90, "quality_pct": 90,
              "terms_pct": 90, "on_time_pct": 95}  # fmt: skip
    both = with_opening(card, before)
    assert (both["orders"], both["score"], both["on_time_pct"]) == (10, 90, "95")
    assert with_opening(card, None) == card
    assert with_opening({**card, "orders": 5}, before)["score"] == 40


def test_an_earlier_record_is_typed_in_by_who_manages_vendors(acx: Acx) -> None:
    b, _v, _team = setup(acx)
    rel = acx.client.get(f"{API}/vendors/relationships", headers=b.admin).json()[0]["id"]
    url = f"{API}/vendors/relationships/{rel}/opening-record"
    body = {"orders": 9, "price_pct": 90, "delivery_pct": 91, "quality_pct": 92,
            "terms_pct": 93, "on_time_pct": 95}  # fmt: skip
    r = acx.client.put(url, json=body, headers=b.admin)
    assert r.status_code == 200 and r.json() == body
    assert (
        acx.client.put(url, json={**body, "on_time_pct": 101}, headers=b.admin).status_code == 422
    )
    nobody = acx.member(b, "accounts_finance")[1]
    assert acx.client.put(url, json=body, headers=nobody).status_code == 403


def test_equipment_on_a_service_order(acx: Acx) -> None:
    b, v, team = setup(acx)
    order = released(acx, b, v, team)["id"]
    url = f"{API}/service-orders/{order}/equipment"
    crane = {"name": "Mobile crane", "owner": "contractor", "qty": 2}
    made = acx.client.post(url, json=crane, headers=b.admin)
    assert made.status_code == 201, made.text
    backwards = {**crane, "from_date": "2026-02-02", "to_date": "2026-01-01"}
    assert acx.client.post(url, json=backwards, headers=b.admin).status_code == 409
    view = acx.client.get(f"{API}/service-orders/{order}", headers=b.admin).json()
    assert [e["name"] for e in view["equipment"]] == ["Mobile crane"]
    assert acx.client.delete(f"{url}/{made.json()['id']}", headers=b.admin).status_code == 204
    assert acx.client.delete(f"{url}/{made.json()['id']}", headers=b.admin).status_code == 404


def test_the_next_number_follows_the_highest_in_use(world: World) -> None:
    """A number that went missing must not make the next one a repeat."""
    org = world.org()
    world.entitle(org, *CAPS)
    s = Requisitions(world, org).build()
    made = [s.requisition().json() for _ in range(3)]
    assert [m["number"] for m in made] == ["REQ-EPC-0001", "REQ-EPC-0002", "REQ-EPC-0003"]
    with owner_engine().begin() as conn:
        conn.execute(text("DELETE FROM requisitions WHERE id = :r"), {"r": made[1]["id"]})
    assert s.requisition().json()["number"] == "REQ-EPC-0004"
