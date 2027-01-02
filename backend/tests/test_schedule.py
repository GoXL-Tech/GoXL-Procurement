"""The project schedule: drafted from a BOQ, moved, frozen, measured, and its documents."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from app.core.principal import OrgKind
from app.core.sheets import read_workbook
from app.modules.schedule import engine, reading, stages
from tests.access_harness import Acx, Buyer
from tests.conftest import Org
from tests.test_costing import ROWS, Site
from tests.test_costing import buyer as costing_buyer

buyer = costing_buyer
URL = "/api/v1/schedule"


@pytest.fixture
def site(acx: Acx, buyer: Buyer) -> Site:
    acx.world.entitle(Org(buyer.org_id, OrgKind.BUYER), "schedule.planning", "planner.schedule")
    made = Site(acx, buyer)
    made.create(made.upload(ROWS))
    return made


def at(site: Site, rest: str = "") -> str:
    return f"{URL}/projects/{site.project}{rest}"


def drafted(site: Site) -> Any:
    body = {"start_date": "2027-01-04", "months": 10}
    return site.call("POST", at(site, "/draft"), 201, json=body)


def named(schedule: Any, name: str) -> Any:
    return next(a for a in schedule["activities"] if a["name"].startswith(name))


def test_work_is_put_in_its_stage() -> None:
    for words, stage in {
        "Waterproofing of the concrete roof": "water",
        "RCC M25 in columns": "rcc",
        "RCC M25 in footings": "found",
        "Supply of 11 kV XLPE cable": "elec",
        "Gate valve 100 mm": "pipe",
        "Scaffolding for painting": "other",
        "Something nobody foresaw": "other",
    }.items():
        assert stages.stage_of(words) == stage, words


def test_a_draft_follows_the_boq_and_moves_together(site: Site) -> None:
    before = site.call("GET", at(site))
    assert (before["drafted"], before["lines"], before["months"]) == (False, 3, 6)
    s = drafted(site)
    assert [a["name"] for a in s["activities"]][:2] == [
        "Mobilisation and site setup",
        "Earthwork and excavation",
    ]
    assert s["days_over"] == 0 and sum(s["value_by_month"]) == pytest.approx(18_50_000_00, abs=9)
    earth, found = named(s, "Earthwork"), named(s, "Piling")
    assert (found["follows"], found["lines"], earth["lines"]) == (earth["id"], 1, 1)
    # 500 cum at 120 a day is under five gang-days, so one gang is enough.
    assert (earth["gang_days"], earth["gangs"]) == (4.2, 1)

    longer = site.call(
        "PATCH", at(site, f"/activities/{earth['id']}"), json={"days": earth["days"] + 10}
    )
    moved = named(longer, "Piling")
    late = dt.date.fromisoformat(moved["start"]) - dt.date.fromisoformat(found["start"])
    assert late.days == 10
    circle = {"json": {"follows": found["id"]}}
    site.call("PATCH", at(site, f"/activities/{earth['id']}"), 409, **circle)
    site.call("DELETE", at(site, f"/activities/{earth['id']}"), 409)  # it has BOQ lines
    half = site.call("PATCH", at(site), json={"months": 5})
    assert named(half, "Piling")["days"] == pytest.approx(found["days"] / 2, abs=1)


def test_freezing_gives_the_buying_plan_its_dates(site: Site) -> None:
    site.masters()
    s = drafted(site)
    done = site.call("POST", at(site, "/baseline"))
    assert done["buying_dates"] == done["items"] == 4
    plan = site.call("GET", f"/api/v1/planner/projects/{site.project}")["items"]
    steel = next(r for r in plan if r["description"] == "TMT steel")
    assert steel["needed_on_site"] == named(s, "Concrete")["start"]
    assert steel["lead_time_days"] == 15

    rcc = named(s, "Concrete")
    url = at(site, f"/activities/{rcc['id']}")
    middle = dt.date.fromisoformat(rcc["start"]) + dt.timedelta(days=rcc["days"] // 2)
    site.call("PATCH", url, json={"percent": 20, "started_on": rcc["start"]})
    now = site.call("GET", at(site), params={"as_of": middle.isoformat()})
    a = named(now, "Concrete")
    assert (a["planned_percent"], a["state"]) == (50, "delayed")
    assert a["forecast_finish"] > a["baseline_finish"]
    assert now["progress"]["delayed"] >= 1
    # The plan is moved later, and what it is measured against stays.
    site.call("PATCH", url, json={"days": rcc["days"] + 30})
    assert named(site.call("GET", at(site)), "Concrete")["baseline_finish"] == rcc["finish"]
    site.call("POST", at(site, "/baseline"))  # again: the same rows, no second ones
    again = site.call("GET", f"/api/v1/planner/projects/{site.project}")["items"]
    assert len(again) == len(plan)


def test_documents_give_time_limits(site: Site) -> None:
    drafted(site)
    words = (
        b"The completion period shall be 8 months. The contractor shall complete the"
        b" foundation within 30 days of handing over the site."
    )
    send = {"files": {"file": ("Contract agreement R0.txt", words)}}
    d = site.call("POST", at(site, "/documents"), 201, **send)
    assert (d["kind"], d["months"], d["revision"]) == ("contract", 8, 0)
    assert d["limits"][0]["days"] == 30
    send = {"files": {"file": ("Contract agreement R1.txt", words + b" ")}}
    assert site.call("POST", at(site, "/documents"), 201, **send)["revision"] == 1
    s = site.call("POST", f"{URL}/documents/{d['id']}/limits/0/milestone", 201)
    assert named(s, "Milestone")["milestone"] is True
    assert any("Piling and foundations ends" in a["text"] for a in s["advice"])
    site.call("POST", f"{URL}/documents/{d['id']}/limits/0/milestone", 409)
    site.call("PATCH", f"{URL}/documents/{d['id']}", json={"kind": "drawing"})
    assert site.call("GET", f"{URL}/documents/{d['id']}/link")["url"]
    site.call("DELETE", f"{URL}/documents/{d['id']}", 204)
    assert reading.limits_in("pay within 7 days") == []
    assert reading.kind_of("GA-101 layout.pdf") == "drawing"


def test_excel_and_who_may_change_it(acx: Acx, site: Site) -> None:
    site.call("GET", at(site, "/schedule.xlsx"), 409)
    drafted(site)
    r = acx.client.get(at(site, "/schedule.xlsx"), headers=site.b.admin)
    book = dict(read_workbook(r.content))
    assert "Schedule" in book and book["Manpower"][0][1] == "2027-01"
    body = {"start_date": "2027-01-04", "months": 3}
    site.call("POST", at(site, "/draft"), 403, as_=site.role("ceo"), json=body)
    site.call("GET", at(site), as_=site.role("ceo"))
    site.call("GET", at(site), 403, as_=site.role("store_manager"))
    other = acx.buyer()
    acx.world.entitle(Org(other.org_id, OrgKind.BUYER), "schedule.planning", "costing.control")
    site.call("GET", at(site), 404, as_=other.admin)


def test_a_project_without_a_boq_uses_its_items() -> None:
    items = [
        {
            "id": "1",
            "code": "TMT-1",
            "description": "TMT bar Fe500D",
            "unit": "MT",
            "quantity": "10",
            "rate_paise": 60_000_00,
            "service": False,
        }
    ]
    [line] = engine.from_items(items)
    assert (line.stage, line.value_paise, line.labour_paise) == ("rcc", 6_00_000_00, 72_000_00)
    made = engine.draft([line], 10, iter("abcdefgh").__next__)
    assert [a.stage for a in made] == ["prelim", "rcc", "test", "hand"]
