"""Project & CAPEX Setup (screen 7): the four-step wizard.

The wizard ends in one act — the project, its departments, its CAPEX plan and every
allocation together — so most of what matters here is that the act is whole and that the
money adds up exactly. The rounding rule is BRG-Q2, decided 4 Dec 2026: nearest paisa,
half up, with the remainder on allocations going to the largest share.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import text

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind, Principal
from app.modules.capex import money
from tests.conftest import Org, World

API = "/api/v1/capex"
CAPS = ("capex.setup",)
PERMS = ("capex.manage", "capex.view", "projects.manage", "projects.view_all")


def _user(world: World, org: Org) -> uuid.UUID:
    user_id = uuid.uuid4()
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, org_id, full_name, email, status)"
                " VALUES (:id, :o, 'Setup', :e, 'active')"
            ),
            {"id": user_id, "o": org.id, "e": f"{user_id}@example.test"},
        )
        conn.execute(
            text(
                "INSERT INTO user_roles (org_id, user_id, role_code) VALUES (:o, :u, 'super_admin')"
            ),
            {"o": org.id, "u": user_id},
        )
    return user_id


class Wizard:
    def __init__(self, world: World) -> None:
        self.world = world
        self.org = world.org()
        world.entitle(self.org, *CAPS)
        token = uuid.uuid4().hex
        world.auth.tokens[token] = Principal(
            user_id=_user(world, self.org),
            org_id=self.org.id,
            org_kind=self.org.kind,
            permissions=frozenset(PERMS),
        )
        self.headers = {"Authorization": f"Bearer {token}"}
        self.draft_id: str = ""

    def start(self, **over: Any) -> dict[str, Any]:
        body = {
            "business_model": "epc",
            "code": f"EPC-{uuid.uuid4().hex[:6].upper()}",
            "name": "Dahej Utilities",
            "client": "Gujarat Polymers",
            "duration_months": 18,
            "target_saving_bp": 500,
        }
        body.update(over)
        response = self.world.client.post(f"{API}/drafts", json=body, headers=self.headers)
        assert response.status_code == 201, response.text
        self.draft_id = response.json()["id"]
        return dict(response.json())

    def paste(self, text_block: str) -> Any:
        return self.world.client.post(
            f"{API}/drafts/{self.draft_id}/boq/paste",
            json={"text": text_block},
            headers=self.headers,
        )

    def departments(self, rows: list[dict[str, Any]]) -> Any:
        return self.world.client.put(
            f"{API}/drafts/{self.draft_id}/departments",
            json={"departments": rows},
            headers=self.headers,
        )

    def create(self) -> Any:
        return self.world.client.post(
            f"{API}/drafts/{self.draft_id}/create", json=None, headers=self.headers
        )

    def totals(self) -> dict[str, Any]:
        return dict(
            self.world.client.get(
                f"{API}/drafts/{self.draft_id}/totals", headers=self.headers
            ).json()
        )


BOQ = "description,uom,quantity,rate\nOPC 53 cement,bag,4000,410.50\nTMT bar,kg,50000,62.75\n"


@pytest.fixture
def wizard(world: World) -> Wizard:
    w = Wizard(world)
    w.start()
    return w


# -- CAPEX's own arithmetic (the rounding rule itself: tests/test_money.py) ------------------------


def test_a_line_value_rounds_to_the_nearest_paisa() -> None:
    # 1200.333 sqm at Rs 180.00 = Rs 216,059.94
    assert money.line_value_paise(Decimal("1200.333"), 18000) == 21605994
    # half goes up
    assert money.line_value_paise(Decimal("1.005"), 100) == 101


# -- step 1 and 2 ---------------------------------------------------------------------------


def test_a_draft_starts_empty_and_takes_the_project_details(wizard: Wizard) -> None:
    draft = wizard.world.client.get(
        f"{API}/drafts/{wizard.draft_id}", headers=wizard.headers
    ).json()

    assert draft["name"] == "Dahej Utilities"
    assert draft["project_id"] is None
    assert draft["lines"] == []
    assert draft["totals"]["tender_value_paise"] == 0


def test_a_pasted_boq_becomes_lines_with_values(wizard: Wizard) -> None:
    pasted = wizard.paste(BOQ)

    assert pasted.status_code == 200, pasted.text
    lines = pasted.json()
    assert len(lines) == 2
    assert lines[0]["description"] == "OPC 53 cement"
    assert lines[0]["tender_rate_paise"] == 41050, "a rate typed in rupees is stored as paise"
    assert lines[0]["value_paise"] == 4000 * 41050


def test_a_boq_with_one_bad_row_imports_nothing(wizard: Wizard) -> None:
    refused = wizard.paste(
        "description,uom,quantity,rate\nCement,bag,4000,410.50\nSteel,kg,lots,62.75\n"
    )

    assert refused.status_code == 409
    assert "row 3" in refused.json()["detail"]
    assert wizard.totals()["lines"] == 0


def test_a_boq_column_nobody_asked_for_is_refused(wizard: Wizard) -> None:
    refused = wizard.paste("description,uom,quantity,rate,margin\nCement,bag,10,5,99\n")

    assert refused.status_code == 409
    assert "margin" in refused.json()["detail"]


def test_a_boq_needs_the_four_documented_columns(wizard: Wizard) -> None:
    refused = wizard.paste("description,uom,quantity\nCement,bag,10\n")

    assert refused.status_code == 409
    assert "rate" in refused.json()["detail"]


# -- step 3 ---------------------------------------------------------------------------------


def test_the_quantity_formulator(wizard: Wizard) -> None:
    """driver quantity times factor, plus waste (screenshot 07c)."""
    added = wizard.world.client.post(
        f"{API}/drafts/{wizard.draft_id}/lines",
        json={
            "description": "Shuttering plywood",
            "uom": "sqm",
            "tender_rate_paise": 95000,
            "driver_qty": "1000",
            "factor": "1.2",
            "waste_bp": 500,
            "line_type": "material",
        },
        headers=wizard.headers,
    )

    assert added.status_code == 201, added.text
    line = added.json()
    assert line["quantity"] == "1260.000", "1000 x 1.2, plus 5% waste"
    assert line["value_paise"] == money.line_value_paise(Decimal("1260"), 95000)


def test_a_line_needs_a_quantity_or_a_formula(wizard: Wizard) -> None:
    refused = wizard.world.client.post(
        f"{API}/drafts/{wizard.draft_id}/lines",
        json={"description": "Mystery", "uom": "no", "tender_rate_paise": 100},
        headers=wizard.headers,
    )

    assert refused.status_code == 409
    assert "quantity" in refused.json()["detail"]


def test_the_totals_follow_the_target_saving(wizard: Wizard) -> None:
    wizard.paste(BOQ)

    totals = wizard.totals()

    tender = 4000 * 41050 + 50000 * 6275
    assert totals["tender_value_paise"] == tender
    assert totals["capex_budget_paise"] == money.after_saving_paise(tender, 500)
    assert totals["planned_saving_paise"] == tender - totals["capex_budget_paise"]


def test_a_line_can_be_removed(wizard: Wizard) -> None:
    lines = wizard.paste(BOQ).json()

    gone = wizard.world.client.delete(
        f"{API}/drafts/{wizard.draft_id}/lines/{lines[0]['id']}", headers=wizard.headers
    )

    assert gone.status_code == 204
    assert wizard.totals()["lines"] == 1


# -- step 4: one act --------------------------------------------------------------------------


def test_the_wizard_creates_the_project_the_plan_and_the_allocations(wizard: Wizard) -> None:
    wizard.paste(BOQ)
    wizard.departments(
        [
            {"name": "Civil", "capex_share_bp": 6000},
            {"name": "Mechanical", "capex_share_bp": 2500},
            {"name": "Electrical", "capex_share_bp": 1500},
        ]
    )

    created = wizard.create()

    assert created.status_code == 201, created.text
    plan = created.json()
    budget = plan["capex_budget_paise"]
    assert budget == wizard.totals()["capex_budget_paise"]
    assert sum(a["amount_paise"] for a in plan["allocations"]) == budget, (
        "every rupee of the budget is allocated"
    )
    assert sorted(a["share_bp"] for a in plan["allocations"]) == [1500, 2500, 6000]

    project = wizard.world.client.get(
        f"/api/v1/projects/{plan['project_id']}", headers=wizard.headers
    ).json()
    assert project["status"] == "active", "the wizard ends with a live project"
    assert project["capex_share_total_bp"] == 10000


def test_a_draft_cannot_be_used_twice(wizard: Wizard) -> None:
    wizard.paste(BOQ)
    wizard.departments([{"name": "Civil", "capex_share_bp": 10000}])
    assert wizard.create().status_code == 201

    again = wizard.create()

    assert again.status_code == 409
    assert "already been used" in again.json()["detail"]


def test_a_project_is_not_created_without_its_departments(wizard: Wizard) -> None:
    wizard.paste(BOQ)

    refused = wizard.create()

    assert refused.status_code == 409
    assert "departments" in refused.json()["detail"]
    assert wizard.world.client.get("/api/v1/projects", headers=wizard.headers).json() == []


def test_a_plan_is_not_created_without_a_boq(wizard: Wizard) -> None:
    wizard.departments([{"name": "Civil", "capex_share_bp": 10000}])

    refused = wizard.create()

    assert refused.status_code == 409
    assert "BOQ" in refused.json()["detail"]
    assert wizard.world.client.get("/api/v1/projects", headers=wizard.headers).json() == []


def test_department_shares_must_total_one_hundred_percent(wizard: Wizard) -> None:
    refused = wizard.departments(
        [{"name": "Civil", "capex_share_bp": 6000}, {"name": "Mechanical", "capex_share_bp": 2000}]
    )

    assert refused.status_code == 409
    assert "100%" in refused.json()["detail"]


def test_a_duplicate_project_code_leaves_nothing_behind(world: World) -> None:
    """The whole act is one transaction: if the project refuses, no plan is left over."""
    first = Wizard(world)
    draft = first.start()
    first.paste(BOQ)
    first.departments([{"name": "Civil", "capex_share_bp": 10000}])
    assert first.create().status_code == 201

    second = Wizard(world)
    second.world = first.world
    second.org = first.org
    second.headers = first.headers
    second.start(code=draft["code"])
    second.paste(BOQ)
    second.departments([{"name": "Civil", "capex_share_bp": 10000}])

    refused = second.create()

    assert refused.status_code == 409
    with owner_engine().connect() as conn:
        plans = conn.execute(
            text("SELECT count(*) FROM capex_plans WHERE org_id = :o"), {"o": first.org.id}
        ).scalar_one()
    assert plans == 1, "the refused run left no plan behind"


# -- afterwards -------------------------------------------------------------------------------


def test_the_plan_is_readable_for_projects_and_budget(wizard: Wizard) -> None:
    wizard.paste(BOQ)
    wizard.departments([{"name": "Civil", "capex_share_bp": 10000}])
    project_id = wizard.create().json()["project_id"]

    plan = wizard.world.client.get(
        f"{API}/projects/{project_id}/plan", headers=wizard.headers
    ).json()

    assert plan["capex_budget_paise"] > 0
    assert len(plan["allocations"]) == 1


def test_one_company_cannot_see_anothers_draft(wizard: Wizard, world: World) -> None:
    outsider = Wizard(world)

    assert (
        world.client.get(f"{API}/drafts/{wizard.draft_id}", headers=outsider.headers).status_code
        == 404
    )


def test_the_endpoints_need_their_permissions(wizard: Wizard, world: World) -> None:
    token = uuid.uuid4().hex
    world.auth.tokens[token] = Principal(
        user_id=uuid.uuid4(),
        org_id=wizard.org.id,
        org_kind=wizard.org.kind,
        permissions=frozenset({"capex.view"}),
    )
    viewer = {"Authorization": f"Bearer {token}"}

    assert world.client.get(f"{API}/drafts", headers=viewer).status_code == 200
    assert world.client.post(f"{API}/drafts", json={}, headers=viewer).status_code == 403


def test_without_the_licence_the_module_is_not_there(world: World) -> None:
    org = world.org()  # deliberately not entitled
    token = uuid.uuid4().hex
    world.auth.tokens[token] = Principal(
        user_id=_user(world, org),
        org_id=org.id,
        org_kind=org.kind,
        permissions=frozenset(PERMS),
    )

    assert (
        world.client.get(f"{API}/drafts", headers={"Authorization": f"Bearer {token}"}).status_code
        == 404
    )


def test_every_plan_is_listed_for_projects_and_budget(wizard: Wizard) -> None:
    """Without this the screen would ask for one project's plan at a time."""
    wizard.paste(BOQ)
    wizard.departments([{"name": "Civil", "capex_share_bp": 10000}])
    created = wizard.create().json()

    listed = wizard.world.client.get(f"{API}/plans", headers=wizard.headers).json()

    assert [p["project_id"] for p in listed] == [created["project_id"]]
    assert listed[0]["capex_budget_paise"] == created["capex_budget_paise"]


def test_one_company_s_plans_do_not_reach_another(wizard: Wizard, world: World) -> None:
    wizard.paste(BOQ)
    wizard.departments([{"name": "Civil", "capex_share_bp": 10000}])
    wizard.create()
    outsider = Wizard(world)

    assert world.client.get(f"{API}/plans", headers=outsider.headers).json() == []


# -- committed against the plan (Projects & Budget, Department Views) --------------------------


def _committed(amounts: dict[str, dict[str, int]] | None) -> None:
    """Stand in for Purchase Orders, which the composition root wires when a company has
    licensed it."""
    from app.modules.capex.public import register_committed

    register_committed(None if amounts is None else (lambda db, actor: amounts))


@pytest.fixture
def planned(wizard: Wizard) -> Any:
    """A live project with a plan; the commitment reader is taken away afterwards,
    because it is global to the process."""
    wizard.paste(BOQ)
    wizard.departments([{"name": "Civil", "capex_share_bp": 10000}])
    created = wizard.create()
    assert created.status_code == 201, created.text
    yield wizard, created.json()
    _committed(None)


def test_without_purchase_orders_the_plan_says_nothing_about_commitment(planned: Any) -> None:
    """A company that does not record orders has not committed zero; the figures are null
    and the screen is told the difference."""
    wizard, plan = planned
    _committed(None)

    read = wizard.world.client.get(
        f"{API}/projects/{plan['project_id']}/plan", headers=wizard.headers
    ).json()

    assert read["committed_known"] is False
    assert read["committed_paise"] is None
    assert read["remaining_paise"] is None
    assert read["capex_used_bp"] is None


def test_a_project_nobody_has_ordered_against_is_a_real_zero(planned: Any) -> None:
    wizard, plan = planned
    _committed({})

    read = wizard.world.client.get(
        f"{API}/projects/{plan['project_id']}/plan", headers=wizard.headers
    ).json()

    assert read["committed_known"] is True
    assert read["committed_paise"] == 0
    assert read["orders"] == 0
    assert read["remaining_paise"] == plan["capex_budget_paise"]


def test_the_plan_carries_what_has_been_committed_against_it(planned: Any) -> None:
    wizard, plan = planned
    budget = plan["capex_budget_paise"]
    _committed({plan["project_id"]: {"orders": 3, "committed_paise": budget // 4}})

    read = wizard.world.client.get(
        f"{API}/projects/{plan['project_id']}/plan", headers=wizard.headers
    ).json()

    assert read["orders"] == 3
    assert read["committed_paise"] == budget // 4
    assert read["remaining_paise"] == budget - budget // 4
    assert read["capex_used_bp"] == 2500, "a quarter of the approved CAPEX"


def test_the_projects_and_budget_list_carries_it_too(planned: Any) -> None:
    wizard, plan = planned
    _committed({plan["project_id"]: {"orders": 1, "committed_paise": 100_000}})

    rows = wizard.world.client.get(f"{API}/plans", headers=wizard.headers).json()

    assert [r["committed_paise"] for r in rows] == [100_000]
    assert all(r["committed_known"] for r in rows)


def test_a_roll_up_reading_the_plans_itself_gets_no_commitment(planned: Any) -> None:
    """The Dashboard and Analytics & Reports read `plans(db)` without a person and fetch
    commitment from their own source; adding it here would be the same figure twice."""
    wizard, plan = planned
    _committed({plan["project_id"]: {"orders": 1, "committed_paise": 100_000}})

    with tenant_session(org_id=wizard.org.id, org_kind=OrgKind.BUYER) as db:
        from app.modules.capex.public import plans

        rows = plans(db)

    assert "committed_paise" not in rows[0]
