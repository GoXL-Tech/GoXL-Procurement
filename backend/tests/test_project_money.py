"""Projects & Budget from tender to what is left, project setup's first guesses, and a plan
made from the approved items."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.core import phasing
from tests.access_harness import Acx
from tests.conftest import World
from tests.test_capex import Wizard
from tests.test_packages import Together
from tests.test_planner import Planning, planning  # noqa: F401

BOQ = """description,uom,quantity,rate
OPC 53 cement,bag,1000,400
LT XLPE cable,m,500,800
Scaffolding work,sqm,100,300
"""


def test_a_description_says_what_kind_of_line_it_is() -> None:
    assert phasing.guess("OPC 53 grade cement").department == "Civil"
    assert phasing.guess("Laying of cable").service
    assert not phasing.guess("Laying of cable", service=False).service
    assert phasing.guess("Something new").category == "Tools & Consumables"
    assert sum(phasing.shares({"a": 1, "b": 1, "c": 1}).values()) == 10_000


def test_setup_reads_kinds_departments_and_dates_from_the_boq(world: World) -> None:
    w = Wizard(world)
    w.start(start_date="2027-01-01", duration_months=10)
    assert w.paste(BOQ).status_code == 200
    at = f"/api/v1/capex/drafts/{w.draft_id}"

    def read() -> dict[str, Any]:
        return dict(world.client.get(at, headers=w.headers).json())

    draft = read()
    assert [x["line_type"] for x in draft["lines"]] == ["material", "material", "service"]
    assert {d["name"] for d in draft["ready_departments"]} >= {"Civil", "Electrical"}
    assert sum(d["capex_share_bp"] for d in draft["ready_departments"]) == 10_000
    cable = next(i for i in draft["calendar"] if "cable" in i["description"])
    assert (cable["needed_on_site"], cable["lead_time_days"]) == ("2027-05-17", 35)
    assert cable["release_rfq_by"] == "2027-04-12"
    assert sum(m["capex_paise"] for m in draft["phasing"]) == sum(
        i["capex_value_paise"] for i in draft["calendar"]
    )

    line = draft["lines"][1]
    body = {k: line[k] for k in ("description", "uom", "tender_rate_paise", "line_type")}
    changed = world.client.put(
        f"{at}/lines/{line['id']}", json={**body, "quantity": "900"}, headers=w.headers
    )
    assert changed.status_code == 200, changed.text
    after = read()["lines"]
    assert [x["id"] for x in after] == [x["id"] for x in draft["lines"]]
    assert after[1]["quantity"] == "900.000"

    # People can only be put on the team by somebody who may do that.
    w.departments(draft["ready_departments"])
    person = {"user_id": str(world.org().id), "project_role": "project_manager"}
    refused = world.client.post(f"{at}/create", json={"team": [person]}, headers=w.headers)
    assert refused.status_code == 403


def test_the_budget_follows_what_is_asked_for_and_ordered(acx: Acx) -> None:
    t = Together(acx)
    with_plan = t.r.project_id
    before = t.call("GET", f"capex/projects/{with_plan}/control", ok=200)
    sand = next(i for i in before["items"] if i["description"] == "sand")
    assert sand["ordered_qty"] == "0" and sand["warning"] is None
    assert before["project"]["tender_value_paise"] is None  # no plan is recorded

    t.approved(cement="1", sand="900", steel="10")
    now = t.call("GET", f"capex/projects/{with_plan}/control", ok=200)
    sand = next(i for i in now["items"] if i["description"] == "sand")
    assert (sand["asked_qty"], sand["warning"]) == ("900.000", None)
    assert now["project"]["asked_paise"] > before["project"]["asked_paise"]

    order = t.call("GET", "purchase-orders", ok=200)[0]
    cement = next(i for i in now["items"] if i["item_id"] == t.items["cement"])
    assert float(cement["ordered_qty"]) == float(order["items"][0]["quantity"])
    assert cement["committed_paise"] > 0 and cement["last_rate_paise"] > 0


def test_a_plan_is_made_from_the_approved_items(planning: Planning) -> None:  # noqa: F811
    client, at = planning.world.client, f"/api/v1/planner/projects/{planning.project_id}"
    start = (date.today() - timedelta(days=20)).isoformat()
    made = client.post(
        f"{at}/from-boq", json={"start_date": start, "months": 12}, headers=planning.planner
    )
    assert made.status_code == 200, made.text
    assert made.json()["added"] == 1
    again = client.post(
        f"{at}/from-boq", json={"start_date": start, "months": 12}, headers=planning.planner
    )
    assert again.json() == {"added": 0, "kept": 1, "without_quantity": 0}
    assert planning.row()["quantity"]

    everywhere = client.get("/api/v1/planner/all", headers=planning.planner).json()
    assert [len(i["projects"]) for i in everywhere["items"]] == [1]

    told = client.post(f"{at}/notify", headers=planning.planner)
    assert told.status_code == 200, told.text
    assert told.json()["items"] == (1 if planning.row()["status"] != "upcoming" else 0)
    assert client.post(f"{at}/notify", headers=planning.planner).json()["items"] == 0
