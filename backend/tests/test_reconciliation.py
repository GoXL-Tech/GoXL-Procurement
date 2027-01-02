"""Material reconciliation: needed, ordered, received and used, and who may enter it."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest

from app.core.principal import OrgKind
from tests.access_harness import Acx, Buyer
from tests.conftest import Org
from tests.test_costing import HEAD, Site
from tests.test_costing import buyer as costing_buyer
from tests.test_receiving import Receiving

buyer = costing_buyer
URL = "/api/v1/reconciliation"
COSTING = ("costing.control", "capex.setup")
STEEL, WIRE = "Providing and fixing TMT reinforcement Fe500D", "Binding wire 18 SWG"
ROWS = [
    HEAD,
    ["1", "Providing and laying RCC M25 grade concrete in footings", "Cum", 100, 8000, 800000],
    ["2", STEEL, "MT", 10, 90000, 900000],
    ["3", "Brick work 230 mm thick, bricks free issue by client", "Cum", 20, 2000, 40000],
]


@pytest.fixture
def site(acx: Acx, buyer: Buyer) -> Site:
    acx.world.entitle(
        Org(buyer.org_id, OrgKind.BUYER),
        "reconciliation.materials",
        "purchase_orders.core",
        "quotations.core",
        "rfq.core",
        "requisitions.core",
        "vendors.management",
    )
    made = Site(acx, buyer)
    made.create(made.upload(ROWS))
    return made


def see(site: Site, **kw: Any) -> Any:
    return site.call("GET", f"{URL}/projects/{site.project}", **kw)


def row(got: Any, words: str) -> Any:
    return next(m for m in got["materials"] if words in m["name"])


def enter(site: Site, *rows: dict[str, Any], want: int = 200, **kw: Any) -> Any:
    body = {"materials": list(rows)}
    return site.call("PUT", f"{URL}/projects/{site.project}", want, json=body, **kw)


def test_use_is_compared_with_the_norm(site: Site) -> None:
    wire = row(see(site), WIRE)
    assert (wire["kind"], wire["needed"], wire["unit"]) == ("consumable", "90", "kg")
    assert (wire["ordered"], wire["received"], wire["result"]) == ("0", None, "no_progress")
    for used, result in (("45", "matches"), ("46.35", "matches"), ("46.351", "excess"),
                         ("43.65", "matches"), ("43.649", "under")):  # fmt: skip
        got = row(enter(site, {"key": wire["key"], "done_percent": "50", "used": used}), WIRE)
        assert (got["should_use"], got["used"], got["result"]) == ("45", used, result)
    # Only what is sent changes: another person's figure stays.
    got = enter(site, {"key": wire["key"], "done_percent": "100"})
    assert row(got, WIRE)["used"] == "43.649" and got["counts"]["under"] == 1


def test_what_the_client_supplies_is_entered_by_hand(site: Site) -> None:
    got = see(site)
    free = [m for m in got["materials"] if m["kind"] == "free_issue"]
    assert free and all(m["ordered"] is None and m["received"] == "0" for m in free)
    got = enter(site, {"key": free[0]["key"], "received": "500"})
    assert next(m for m in got["materials"] if m["key"] == free[0]["key"])["received"] == "500"
    # Everything else is received through Receive Material.
    enter(site, {"key": row(got, WIRE)["key"], "received": "5"}, want=409)


def test_an_order_above_the_need_is_marked_and_a_removed_item_stays(site: Site) -> None:
    site.masters()
    wire = row(see(site), WIRE)
    item = next(x for x in site.lines() if x.get("item_code") == wire["code"])
    at = f"/api/v1/materials/projects/{site.project}/items/{item['item_id']}/opening"
    site.call("PUT", at, json={"ordered_qty": "90", "value_paise": 700000})
    got = row(see(site), WIRE)
    assert (got["ordered"], got["over_ordered"]) == ("90", False)
    site.call("PUT", at, json={"ordered_qty": "91", "value_paise": 700000})
    got = see(site)
    assert row(got, WIRE)["over_ordered"] and got["counts"]["over_ordered"] == 1

    without = {"files": {"file": ("r1.csv", _csv([r for r in ROWS if r[1] != STEEL]))}}
    rev = site.call("POST", f"/projects/{site.project}/revisions", 201, **without)
    site.call("POST", f"/revisions/{rev['id']}/decision", json={"approve": True})
    got = row(see(site), WIRE)
    assert (got["needed"], got["ordered"], got["over_ordered"]) == ("0", "91", True)


def _csv(rows: list[list[Any]]) -> bytes:
    return "\n".join(",".join(f'"{c}"' for c in r) for r in rows).encode()


def test_orders_and_accepted_goods_are_read_by_item_code(
    acx: Acx, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reader of the composition root, on a real order with a real receipt."""
    from app.modules.reconciliation import ports, service

    rcv = Receiving(acx)
    acx.world.entitle(Org(rcv.b.org_id, OrgKind.BUYER), "reconciliation.materials", *COSTING)
    challan = rcv.challan("CH-1", "1000").json()
    done = rcv.grn(
        challan["id"],
        qty_received="1000",
        qty_rejected="50",
        quality="passed_with_remarks",
        remarks="50 bags torn",
    )
    assert done.status_code == 201, done.text
    seen: list[ports.Bought] = []

    def ask(ctx_db: Any, actor: Any, project_id: uuid.UUID) -> dict[str, Any]:
        seen.append(ports.bought(ctx_db, actor, project_id))
        return {}

    monkeypatch.setattr(service, "overview", ask)
    team = {"user_id": str(rcv.incharge_id), "project_role": "store_in_charge"}
    added = acx.client.post(f"/api/v1/projects/{rcv.pid}/team", json=team, headers=rcv.b.admin)
    assert added.status_code < 300, added.text
    for who in (rcv.b.admin, rcv.incharge):
        r = acx.client.get(f"{URL}/projects/{rcv.pid}", headers=who)
        assert r.status_code == 200, r.text
    for got in seen:
        assert got.ordered and list(got.ordered.values()) == [Decimal(4000)]
        assert got.received == {next(iter(got.ordered)): Decimal(950)}


def test_bad_figures_are_refused_and_nothing_is_kept(site: Site) -> None:
    key = row(see(site), WIRE)["key"]
    for bad in ({"used": "-1"}, {"done_percent": "101"}, {"used": "1.2345"}, {"rate": "1"}):
        enter(site, {"key": key, **bad}, want=422)
    enter(site, {"key": key, "used": "7"}, {"key": "material|Gold|kg", "used": "1"}, want=409)
    assert row(see(site), WIRE)["used"] == "0"


def test_who_may_see_and_enter(acx: Acx, site: Site) -> None:
    key = row(see(site), WIRE)["key"]
    officer = site.role("procurement_officer")
    got = enter(site, {"key": key, "used": "3"}, as_=officer)
    assert "paise" not in str(got) and "rate" not in str(got)
    see(site, want=403, as_=site.role("accounts_finance"))
    enter(site, {"key": key, "used": "9"}, want=403, as_=site.role("ceo"))
    # A store keeper sees only the projects they work on.
    see(site, want=404, as_=site.role("store_manager"))
    other = acx.buyer()
    acx.world.entitle(Org(other.org_id, OrgKind.BUYER), "reconciliation.materials", *COSTING)
    see(site, want=404, as_=other.admin)
    enter(site, {"key": key, "used": "9"}, want=404, as_=other.admin)
    assert row(see(site), WIRE)["used"] == "3"
