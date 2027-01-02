"""Department Views: a project by its departments and by its stores, and what both rest on:
the store a requisition is for, and departments that keep their identity when edited."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text

from app.core.db import owner_engine
from app.core.principal import OrgKind
from app.core.registry_state import get_registry
from tests.access_harness import Acx
from tests.conftest import Org
from tests.test_purchase_links import SOON, Bought, Yard


def views(b: Bought, h: dict[str, str] | None = None) -> dict[str, Any]:
    path = f"analytics/departments?project_id={b.r.project_id}"
    return dict(b.call("GET", path, h, ok=200))


def store_page(b: Bought, store_id: str, h: dict[str, str] | None = None) -> Any:
    path = f"analytics/departments/stores/{store_id}?project_id={b.r.project_id}"
    return b.call("GET", path, h)


def departments(b: Bought) -> list[dict[str, Any]]:
    return list(b.call("GET", f"projects/{b.r.project_id}/departments", ok=200))


def write(b: Bought, *rows: dict[str, Any]) -> Any:
    path = f"projects/{b.r.project_id}/departments"
    return b.call("PUT", path, json={"departments": list(rows)})


def ask(b: Bought, **over: Any) -> Any:
    body = {"project_id": b.r.project_id, "kind": "material", "item_id": b.r.item_id}
    body |= {"quantity": "10", "required_by": SOON, **over}
    return b.call("POST", "requisitions", b.r.raiser, json=body)


def test_departments_keep_their_requisitions_when_edited(acx: Acx) -> None:
    b = Bought(acx)
    (civil,) = departments(b)
    assert ask(b, department_id=civil["id"]).status_code == 201

    renamed = write(
        b,
        {"id": civil["id"], "name": "Civil works", "capex_share_bp": 7000},
        {"name": "Civil", "capex_share_bp": 3000},
    )
    assert renamed.status_code == 200, renamed.text
    now = {d["name"]: d["id"] for d in renamed.json()}
    assert now["Civil works"] == civil["id"] != now["Civil"]

    # Without an id a department is known by its name, and two may swap names.
    same = write(
        b,
        {"name": "Civil works", "capex_share_bp": 5000},
        {"name": "Civil", "capex_share_bp": 5000},
    )
    assert {d["name"]: d["id"] for d in same.json()} == now
    swapped = write(
        b,
        {"id": now["Civil"], "name": "Civil works", "capex_share_bp": 5000},
        {"id": now["Civil works"], "name": "Civil", "capex_share_bp": 5000},
    )
    assert {d["name"]: d["id"] for d in swapped.json()} == {
        "Civil works": now["Civil"],
        "Civil": now["Civil works"],
    }

    # One that has requisitions stays; one that has none may go.
    refused = write(b, {"id": now["Civil"], "name": "Civil works", "capex_share_bp": 10000})
    assert refused.status_code == 409 and "has requisitions" in refused.json()["detail"]
    assert len(departments(b)) == 2
    assert write(b, {"id": civil["id"], "name": "Civil", "capex_share_bp": 10000}).is_success
    assert [d["id"] for d in departments(b)] == [civil["id"]]

    stranger = {"id": b.r.project_id, "name": "Other", "capex_share_bp": 10000}
    assert write(b, stranger).status_code == 409


def test_a_requisition_is_for_an_open_store_of_its_own_project(acx: Acx) -> None:
    b = Bought(acx)
    yard = Yard(b, b.r.buyer, b.r.project_id)
    path = f"requisitions/stores?project_id={b.r.project_id}"
    assert b.call("GET", path, b.r.raiser, ok=200) == [{"id": yard.store_id, "name": "Main store"}]

    made = ask(b, store_id=yard.store_id).json()
    assert (made["store_id"], made["location"]) == (yard.store_id, "Main store")
    there = ask(b, store_id=yard.store_id, location="Gate 2").json()
    assert there["location"] == "Gate 2"
    assert ask(b, store_id=b.r.project_id).status_code == 409


def test_a_department_shows_its_requests_its_budget_and_what_is_coming(acx: Acx) -> None:
    b = Bought(acx)
    yard = Yard(b, b.r.buyer, b.r.project_id)
    (civil,) = departments(b)
    assert ask(b, department_id=civil["id"], store_id=yard.store_id).status_code == 201
    with owner_engine().begin() as conn:  # the order's own request, as if Civil had asked
        conn.execute(
            text(
                "UPDATE requisitions SET department_id = :d, location = 'main STORE' WHERE id = :r"
            ),
            {"d": civil["id"], "r": b.r.requisition_id},
        )
    found = views(b)
    (row,) = found["departments"]
    assert found["share_total_bp"] == 10000
    # A draft counts as raised and is not open yet, as everywhere else.
    assert (row["raised"], row["open"], row["awaiting_approval"]) == (2, 1, 0)
    assert row["committed_paise"] > 0
    assert [o["id"] for o in row["deliveries"]] == [b.po_id]
    kinds = {k["kind"]: (k["count"], k["open"]) for k in row["kinds"]}
    assert kinds == {"material": (2, 0), "service": (0, 0), "small_store": (0, 0)}
    assert row["stores"] == {yard.store_id: {"count": 2, "open": 0}}
    (store,) = found["stores"]
    assert store["name"] == "Main store" and store["manager"] and store["in_charge"]


def test_a_store_shows_what_is_coming_what_came_and_what_it_holds(acx: Acx) -> None:
    b = Bought(acx)
    yard = Yard(b, b.r.buyer, b.r.project_id)
    with owner_engine().begin() as conn:
        conn.execute(
            text("UPDATE requisitions SET store_id = :s WHERE id = :r"),
            {"s": yard.store_id, "r": b.r.requisition_id},
        )
    before = store_page(b, yard.store_id).json()
    (coming,) = before["deliveries"]
    assert coming["id"] == b.po_id and float(coming["pending"][0]["quantity"]) == 4000
    assert before["stock"]["lines"] == before["receipts"]["count"] == 0
    assert [r["id"] for r in before["requisitions"]["rows"]] == [b.r.requisition_id]

    yard.grn(yard.challan(b.po_id, "1000"), "1000")
    after = store_page(b, yard.store_id).json()
    assert float(after["deliveries"][0]["pending"][0]["quantity"]) == 3000
    (grn,) = after["receipts"]["rows"]
    assert (grn["challan_no"], grn["challan_file"], float(grn["qty_accepted"])) == (
        "C-1",
        "c.pdf",
        1000,
    )
    assert after["receipts"]["copies"] == after["stock"]["lines"] == 1


def test_each_person_sees_their_own_part(acx: Acx) -> None:
    b = Bought(acx)
    yard = Yard(b, b.r.buyer, b.r.project_id)
    other = b.call(
        "POST",
        "inventory/stores",
        json={"project_id": b.r.project_id, "name": "Yard B", "kind": "Yard / laydown"},
        ok=201,
    )
    head, h = acx.member(b.r.buyer, "department_head")
    team = f"projects/{b.r.project_id}/team"
    joined = b.call("POST", team, json={"user_id": str(head), "project_role": "department_head"})
    assert joined.status_code == 204, joined.text
    (civil,) = departments(b)
    assert write(
        b,
        {**civil_row(civil), "head_user_id": str(head), "capex_share_bp": 6000},
        {"name": "Electrical", "capex_share_bp": 4000},
    ).is_success
    mine = views(b, h)
    assert [d["name"] for d in mine["departments"]] == ["Civil"]
    assert mine["project"]["capex_paise"] is None
    assert len(views(b)["departments"]) >= 2
    assert store_page(b, yard.store_id, h).status_code == 404  # may not open stores

    # The manager of one store: that store, and no other.
    (main,) = (x for x in b.call("GET", "inventory/stores", ok=200) if x["id"] == yard.store_id)
    keeper = {"user_id": main["manager_user_id"], "project_role": "store_manager"}
    assert b.call("POST", team, json=keeper).status_code == 204
    assert [s["name"] for s in views(b, yard.h)["stores"]] == ["Main store"]
    assert store_page(b, yard.store_id, yard.h).status_code == 200
    assert store_page(b, other["id"], yard.h).status_code == 404

    # Another company, and a vendor.
    stranger = Bought(acx)
    path = f"analytics/departments?project_id={b.r.project_id}"
    assert stranger.call("GET", path).status_code == 404
    assert b.call("GET", path, b.o.vendor.h).status_code in (403, 404)


def civil_row(d: dict[str, Any]) -> dict[str, Any]:
    return {"id": d["id"], "name": d["name"]}


def test_without_the_other_modules_the_parts_are_left_out(acx: Acx) -> None:
    b = Bought(acx)
    gone = {"inventory.core", "requisitions.core"}
    assert gone <= set(get_registry().capabilities)
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "DELETE FROM organisation_entitlements WHERE org_id = :o"
                " AND capability_id = ANY(:c)"
            ),
            {"o": Org(b.org_id, OrgKind.BUYER).id, "c": list(gone)},
        )
    found = views(b)
    assert found["stores"] is None
    assert all("raised" not in d for d in found["departments"])
