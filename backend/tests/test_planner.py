"""AI Procurement Planner (screen 6): the plan, its dates, and the nudge to engineering.

The setup is the real one — a project, a material on it through Material Master, a team —
because the whole screen is arithmetic on three facts about a real material, and a faked
project line would prove nothing about where those facts come from.

What these tests hold:

* the dates follow the **company's own** release rule, and say so when the company has
  not set one (BRG-C3);
* a delay costs what **BR-207** says and nothing more — no invented sourcing time;
* a figure that depends on something nobody recorded is **null, never zero**: the
  exposure of a project with no contract value, and whether a requisition was raised in
  a company that does not record requisitions;
* the nudge is read off the row's own dates and is labelled `deterministic`, because
  nothing on this screen is written by a model.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.core.db import owner_engine
from tests.conftest import World
from tests.test_requisitions import Setup, _headers, _user

API = "/api/v1/planner"
CAPS = ("planner.schedule", "materials.catalogue", "requisitions.core")
PLANNER_PERMS = ("planner.view", "planner.manage", "planner.notify", "projects.view_all")


class Planning:
    """A company with one project, one material on it, and someone who keeps the plan."""

    def __init__(self, world: World) -> None:
        org = world.org()
        world.entitle(org, *CAPS)
        self.setup = Setup(world, org).build()
        self.world, self.org = world, org
        self.project_id = self.setup.project_id
        self.planner = _headers(world, org, self.setup.admin_id, *PLANNER_PERMS)
        lines = world.client.get(
            f"/api/v1/materials/projects/{self.project_id}/items", headers=self.setup.headers
        ).json()
        assert lines, "the setup puts one material on the project"
        self.line_id = lines[0]["id"]

    def add(self, **over: Any) -> Any:
        body = {
            "project_line_id": self.line_id,
            "quantity": "500",
            "needed_on_site": (date.today() + timedelta(days=60)).isoformat(),
            "lead_time_days": 30,
        }
        body.update(over)
        return self.world.client.post(
            f"{API}/projects/{self.project_id}/items", json=body, headers=self.planner
        )

    def plan(self, headers: dict[str, str] | None = None) -> Any:
        return self.world.client.get(
            f"{API}/projects/{self.project_id}", headers=headers or self.planner
        )

    def row(self) -> dict[str, Any]:
        items = self.plan().json()["items"]
        assert len(items) == 1, items
        return dict(items[0])

    def rule(self, *, buffer_days: int | None = None, due_soon_days: int | None = None) -> None:
        """What the company's Super Admin sets (BRG-C3)."""
        with owner_engine().begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO organisation_settings (org_id, business_model,"
                    " rfq_buffer_days, plan_due_soon_days) VALUES (:o, 'epc', :b, :d)"
                    " ON CONFLICT (org_id) DO UPDATE SET rfq_buffer_days = :b,"
                    " plan_due_soon_days = :d"
                ),
                {"o": self.org.id, "b": buffer_days, "d": due_soon_days},
            )

    def contract_value(self, paise: int | None) -> None:
        with owner_engine().begin() as conn:
            conn.execute(
                text("UPDATE projects SET contract_value_paise = :v WHERE id = :p"),
                {"v": paise, "p": uuid.UUID(self.project_id)},
            )


@pytest.fixture
def planning(world: World) -> Planning:
    return Planning(world)


# -- what goes on the plan ---------------------------------------------------------------


def test_a_planned_material_copies_what_it_is_called_now(planning: Planning) -> None:
    """As a purchase order copies its terms: a later edit in Material Master must not
    rewrite a plan somebody worked to."""
    added = planning.add()

    assert added.status_code == 201, added.text
    row = added.json()
    assert row["description"] == "OPC 53 cement"
    assert row["uom"] == "bag"
    assert row["quantity"] == "500.000"
    assert row["lead_time_source"] == "entered", "no vendor has supplied one (BRG-C1)"


def test_a_material_that_is_not_on_the_project_cannot_be_planned(planning: Planning) -> None:
    refused = planning.add(project_line_id=str(uuid.uuid4()))

    assert refused.status_code == 409
    assert "not on this project" in refused.json()["detail"]


def test_a_planned_material_may_name_the_department_that_buys_it(planning: Planning) -> None:
    civil = planning.setup.departments()[0]["id"]

    mine = planning.add(department_id=civil)

    assert mine.status_code == 201, mine.text
    assert mine.json()["department_id"] == civil
    assert planning.row()["department_id"] == civil


def test_a_department_of_no_such_project_cannot_plan_a_material(planning: Planning) -> None:
    assert planning.add(department_id=str(uuid.uuid4())).status_code in (404, 409, 422)
    assert planning.plan().json()["items"] == []


def test_one_material_has_one_row(planning: Planning) -> None:
    """Two rows for the same material would double every count on the screen."""
    assert planning.add().status_code == 201

    again = planning.add()

    assert again.status_code == 409
    assert "already on the plan" in again.json()["detail"]


def test_a_quantity_or_a_lead_time_below_zero_is_refused(planning: Planning) -> None:
    assert planning.add(quantity="0").status_code == 422
    assert planning.add(lead_time_days=-1).status_code == 422


# -- the dates (BRG-C3) ------------------------------------------------------------------


def test_without_a_company_rule_the_date_is_the_plain_subtraction(planning: Planning) -> None:
    """BRG-C3's documented behaviour until the company sets its own head-start."""
    planning.add(needed_on_site=(date.today() + timedelta(days=60)).isoformat(), lead_time_days=30)

    row = planning.row()

    assert row["release_rfq_by"] == (date.today() + timedelta(days=30)).isoformat()
    assert row["release_rule"] == "plain"
    assert planning.plan().json()["rule"]["set_by_company"] is False


def test_the_companys_own_buffer_moves_the_date_earlier(planning: Planning) -> None:
    planning.rule(buffer_days=7)
    planning.add(needed_on_site=(date.today() + timedelta(days=60)).isoformat(), lead_time_days=30)

    row = planning.row()

    assert row["release_rfq_by"] == (date.today() + timedelta(days=23)).isoformat()
    assert row["release_rule"] == "company"


def test_a_date_already_past_is_overdue(planning: Planning) -> None:
    planning.add(needed_on_site=(date.today() + timedelta(days=10)).isoformat(), lead_time_days=30)

    row = planning.row()

    assert row["status"] == "overdue"
    assert row["days_to_release"] == -20
    assert planning.plan().json()["counts"]["overdue_to_procure"] == 1


def test_due_soon_exists_only_once_the_company_says_how_near_is_near(
    planning: Planning,
) -> None:
    planning.add(needed_on_site=(date.today() + timedelta(days=40)).isoformat(), lead_time_days=30)
    assert planning.row()["status"] == "upcoming", "no window set, so there is no due-soon"

    planning.rule(due_soon_days=14)

    assert planning.row()["status"] == "due_soon"


# -- what a delay costs (BR-207) ---------------------------------------------------------


def test_the_delay_is_what_the_lead_time_alone_costs(planning: Planning) -> None:
    """The reference adds 21 days for sourcing. Nothing here measures that, so nothing
    here claims it — and the screen says as much."""
    planning.add(needed_on_site=(date.today() + timedelta(days=20)).isoformat(), lead_time_days=34)

    row = planning.row()

    assert row["delay_days"] == 14, "ordered today it lands 14 days after it is needed"
    assert "sourcing_time" in {a["id"] for a in planning.plan().json()["not_available"]}


def test_the_exposure_is_half_a_percent_a_week_capped_at_five(planning: Planning) -> None:
    planning.contract_value(100_000_000_00)  # Rs 10 crore
    planning.add(needed_on_site=(date.today() + timedelta(days=20)).isoformat(), lead_time_days=34)

    row = planning.row()

    # 14 days = 2 weeks = 1% of the contract value
    assert row["delay_days"] == 14
    assert row["ld_exposure_paise"] == 100_000_000_00 // 100


def test_the_exposure_stops_at_five_percent(planning: Planning) -> None:
    planning.contract_value(100_000_000_00)
    planning.add(needed_on_site=(date.today() + timedelta(days=5)).isoformat(), lead_time_days=400)

    assert planning.row()["ld_exposure_paise"] == 100_000_000_00 * 5 // 100


def test_a_project_with_no_contract_value_has_no_exposure_figure(planning: Planning) -> None:
    """Not zero: the exposure is a share of the contract value, and a share of an unknown
    is unknown."""
    planning.contract_value(None)
    planning.add(needed_on_site=(date.today() + timedelta(days=5)).isoformat(), lead_time_days=40)

    assert planning.row()["ld_exposure_paise"] is None
    assert planning.plan().json()["counts"]["ld_exposure_paise"] is None


# -- a row somebody has acted on ----------------------------------------------------------


def test_a_material_already_requisitioned_is_not_chased(planning: Planning) -> None:
    planning.add(needed_on_site=(date.today() + timedelta(days=10)).isoformat(), lead_time_days=30)
    raised = planning.setup.requisition()
    assert raised.status_code == 201, raised.text

    row = planning.row()

    assert row["requisition_raised"] is True
    assert row["status"] == "requisition_raised", "its dates no longer matter"
    assert planning.plan().json()["counts"]["overdue_to_procure"] == 0


@pytest.mark.parametrize("status", ["withdrawn", "rejected"])
def test_a_requisition_that_came_to_nothing_does_not_silence_the_row(
    planning: Planning, status: str
) -> None:
    """Nobody is buying the material, so its dates matter as much as they did before."""
    planning.add(needed_on_site=(date.today() + timedelta(days=10)).isoformat(), lead_time_days=30)
    raised = planning.setup.requisition()
    assert raised.status_code == 201, raised.text
    with owner_engine().begin() as conn:
        conn.execute(
            text("UPDATE requisitions SET status = :s WHERE id = :r"),
            {"s": status, "r": uuid.UUID(raised.json()["id"])},
        )

    row = planning.row()

    assert row["requisition_raised"] is False
    assert row["status"] == "overdue"
    assert planning.plan().json()["counts"]["overdue_to_procure"] == 1


def test_where_nobody_records_requisitions_no_row_claims_one_way_or_the_other(
    planning: Planning, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.planner import ports

    planning.add()
    monkeypatch.setattr(ports, "_requisitions", None)

    assert planning.row()["requisition_raised"] is None, "null, not False"


# -- telling engineering -------------------------------------------------------------------


def test_the_nudge_is_read_off_the_rows_own_dates(planning: Planning) -> None:
    item_id = planning.add(
        needed_on_site=(date.today() + timedelta(days=10)).isoformat(), lead_time_days=30
    ).json()["id"]

    sent = planning.world.client.post(f"{API}/items/{item_id}/notify", headers=planning.planner)

    assert sent.status_code == 200, sent.text
    body = sent.json()
    assert body["method"] == "deterministic", "nothing here is written by a model"
    assert "OPC 53 cement" in body["message"]
    assert "lead time 30 days" in body["message"]
    assert body["recipients"] >= 1


def test_the_log_keeps_what_engineering_was_told(planning: Planning) -> None:
    item_id = planning.add().json()["id"]
    planning.world.client.post(f"{API}/items/{item_id}/notify", headers=planning.planner)

    log = planning.world.client.get(
        f"{API}/projects/{planning.project_id}/log", headers=planning.planner
    ).json()

    assert len(log) == 1
    assert log[0]["item_code"].startswith("CEM-")
    assert log[0]["message"] == planning.row()["last_nudge"]["message"]


def test_a_project_with_nobody_on_it_has_nobody_to_tell(planning: Planning) -> None:
    item_id = planning.add().json()["id"]
    with owner_engine().begin() as conn:
        conn.execute(
            text("DELETE FROM project_members WHERE project_id = :p"),
            {"p": uuid.UUID(planning.project_id)},
        )

    refused = planning.world.client.post(f"{API}/items/{item_id}/notify", headers=planning.planner)

    assert refused.status_code == 409
    assert "nobody is on this project's team" in refused.json()["detail"]


# -- who may do what -------------------------------------------------------------------------


def test_seeing_the_plan_and_keeping_it_are_different_rights(planning: Planning) -> None:
    viewer = _headers(
        planning.world, planning.org, planning.setup.admin_id, "planner.view", "projects.view_all"
    )

    assert planning.plan(headers=viewer).status_code == 200
    refused = planning.world.client.post(
        f"{API}/projects/{planning.project_id}/items",
        json={
            "project_line_id": planning.line_id,
            "quantity": "1",
            "needed_on_site": date.today().isoformat(),
            "lead_time_days": 1,
        },
        headers=viewer,
    )
    assert refused.status_code == 403


def test_telling_engineering_is_its_own_right(planning: Planning) -> None:
    item_id = planning.add().json()["id"]
    keeper = _headers(
        planning.world,
        planning.org,
        planning.setup.admin_id,
        "planner.view",
        "planner.manage",
        "projects.view_all",
    )

    sent = planning.world.client.post(f"{API}/items/{item_id}/notify", headers=keeper)

    assert sent.status_code == 403


def test_a_company_without_the_licence_is_not_told_the_screen_exists(world: World) -> None:
    org = world.org()
    user_id = _user(world, org, super_admin=True)
    headers = _headers(world, org, user_id, *PLANNER_PERMS)

    assert world.client.get(f"{API}/projects/{uuid.uuid4()}", headers=headers).status_code == 404


def test_another_companys_plan_is_not_readable(planning: Planning, world: World) -> None:
    other = Planning(world)

    read = world.client.get(f"{API}/projects/{planning.project_id}", headers=other.planner)

    assert read.status_code == 404


# -- what this screen cannot show --------------------------------------------------------------


def test_the_ai_column_is_named_rather_than_written(planning: Planning) -> None:
    """The screen is called the AI Procurement Planner. With no provider approved (D24)
    there is nothing to suggest with, and a sentence invented here would be advice."""
    planning.add()

    absent = {a["id"]: a["reason"] for a in planning.plan().json()["not_available"]}

    assert "ai_suggestion" in absent
    assert "D24" in absent["ai_suggestion"]
    assert "vendor_lead_time" in absent, "every lead time here was typed in by a person"
    assert planning.plan().json()["method"] == "deterministic"
