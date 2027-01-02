"""Dashboard (screen 2) and CEO Summary (screen 3).

This module computes nothing of its own, so what these tests check is not arithmetic but
honesty and wiring: that every figure on the screen came from the module that owns it,
that a figure nobody publishes is **named** rather than drawn as a zero, that a module
which is not installed takes its panel with it, and that the four dashboards and the
designation that lands on each are the reference prototype's own and not invented here.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import text

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind, Principal
from app.core.registry_state import get_registry
from app.modules.analytics import service, sources
from app.platform.workflow import service as workflow
from tests.conftest import Org, World
from tests.test_capex import BOQ, Wizard

API = "/api/v1/analytics"
CAPS = (
    "analytics.dashboard",
    "capex.setup",
    "materials.catalogue",
    "requisitions.core",
    "rfq.core",
    "quotations.core",
    "purchase_orders.core",
    "vendors.management",
)
PERMS = (
    "analytics.dashboard.view",
    "analytics.ceo_summary.view",
    "projects.view_all",
    "projects.manage",
)


class Company:
    """A company with one real project, built by the real CAPEX wizard, and a reader who
    may see both screens."""

    def __init__(self, world: World, *, build: bool = True) -> None:
        self.world = world
        self.wizard = Wizard(world)
        self.org = self.wizard.org
        world.entitle(self.org, *CAPS)
        self.headers = self.person("super_admin")
        self.plan: dict[str, Any] = {}
        if build:
            self.plan = self.build()

    def person(self, *roles: str, also: tuple[str, ...] = ()) -> dict[str, str]:
        """Somebody of this company signed in, with real designations."""
        headers = self.world.user(self.org, *PERMS, *also)
        user_id = self.world.principal(headers).user_id
        _enrol(self.org, user_id, *roles)
        return headers

    def build(self, **over: Any) -> dict[str, Any]:
        """Run the wizard end to end: project, BOQ, departments, CAPEX plan."""
        self.wizard.draft_id = ""
        self.wizard.start(**over)
        self.wizard.paste(BOQ)
        self.wizard.departments(
            [
                {"name": "Civil", "capex_share_bp": 6000},
                {"name": "Mechanical", "capex_share_bp": 4000},
            ]
        )
        created = self.wizard.create()
        assert created.status_code == 201, created.text
        return dict(created.json())

    def dashboard(self, headers: dict[str, str] | None = None, **params: Any) -> Any:
        return self.world.client.get(
            f"{API}/dashboard", params=params, headers=headers or self.headers
        )

    def view(self, name: str | None = None) -> dict[str, Any]:
        response = self.dashboard(**({"view": name} if name else {}))
        assert response.status_code == 200, response.text
        return dict(response.json())

    def summary(self, headers: dict[str, str] | None = None) -> Any:
        return self.world.client.get(f"{API}/ceo-summary", headers=headers or self.headers)

    def ceo(self) -> dict[str, Any]:
        response = self.summary()
        assert response.status_code == 200, response.text
        return dict(response.json())


@pytest.fixture
def company(world: World) -> Company:
    return Company(world)


@pytest.fixture
def without() -> Iterator[Any]:
    """Take named readers off the registry for one test, as if their module were not
    installed, and put them back afterwards."""
    removed: dict[str, Any] = {}

    def drop(*names: str) -> None:
        for name in names:
            reader = sources.reader(name)
            if reader is not None:
                removed[name] = reader
                sources.unregister(name)

    yield drop
    for name, reader in removed.items():
        sources.register(name, reader)


def _enrol(org: Org, user_id: uuid.UUID, *roles: str) -> None:
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, org_id, full_name, email, status)"
                " VALUES (:id, :o, 'Reader', :e, 'active')"
            ),
            {"id": user_id, "o": org.id, "e": f"{user_id}@example.test"},
        )
        for role in roles:
            conn.execute(
                text("INSERT INTO user_roles (org_id, user_id, role_code) VALUES (:o, :u, :r)"),
                {"o": org.id, "u": user_id, "r": role},
            )


def _person(org: Org, *roles: str) -> Principal:
    """A real user row with real designations, because `default_view` reads them."""
    user_id = uuid.uuid4()
    _enrol(org, user_id, *roles)
    return Principal(
        user_id=user_id, org_id=org.id, org_kind=org.kind, permissions=frozenset(PERMS)
    )


def _view_of(org: Org, *roles: str) -> str:
    actor = _person(org, *roles)
    with tenant_session(org_id=org.id, org_kind=org.kind) as db:
        return service.default_view(db, actor)


# -- the four dashboards ------------------------------------------------------------------


def test_the_dashboard_is_one_of_the_prototypes_four_views(company: Company) -> None:
    for name in service.VIEWS:
        body = company.view(name)

        assert body["view"] == name
        assert body["method"] == "deterministic", "no figure on this screen comes from a model"
        assert body["panels"], f"the {name} dashboard served nothing at all"


def test_a_view_nobody_defined_is_refused(company: Company) -> None:
    assert company.dashboard(view="operations").status_code == 422


def test_the_person_lands_on_the_dashboard_for_their_designation(company: Company) -> None:
    org = company.org

    assert _view_of(org, "project_manager") == "management"
    assert _view_of(org, "procurement_officer") == "procurement"
    assert _view_of(org, "engineer_in_charge") == "engineering"
    assert _view_of(org, "department_head") == "engineering"
    assert _view_of(org, "accounts_finance") == "finance"


def test_a_person_with_no_designation_in_the_map_still_gets_a_dashboard(company: Company) -> None:
    assert _view_of(company.org) == "management"


def test_two_designations_do_not_quietly_move_somebody(company: Company) -> None:
    """A Procurement Manager who is also an Engineer-in-charge belongs on procurement."""
    assert _view_of(company.org, "engineer_in_charge", "procurement_manager") == "procurement"


def test_each_person_sees_their_own_dashboard_and_nobody_elses(company: Company) -> None:
    """Founder, 31 Dec 2026: each role sees its own dashboard, a Super Admin all four."""
    accounts = company.person("accounts_finance")

    own = company.dashboard(headers=accounts).json()
    assert (own["view"], own["views"]) == ("finance", ["finance"])
    for name in ("management", "procurement", "engineering"):
        assert company.dashboard(headers=accounts, view=name).status_code == 403
    assert company.view()["views"] == list(service.VIEWS)


def test_two_designations_open_two_dashboards_and_no_more(company: Company) -> None:
    both = company.person("engineer_in_charge", "procurement_manager")

    assert company.dashboard(headers=both).json()["views"] == ["procurement", "engineering"]
    assert company.dashboard(headers=both, view="finance").status_code == 403


def test_the_dashboard_can_be_narrowed_to_one_project(company: Company) -> None:
    other = company.build(code=f"EPC-{uuid.uuid4().hex[:6].upper()}")

    whole = company.view()
    one = company.dashboard(project_id=other["project_id"]).json()

    assert (whole["projects_in_scope"], one["projects_in_scope"]) == (2, 1)
    assert [r["project_id"] for r in one["panels"]["by_project"]] == [other["project_id"]]
    assert one["panels"]["budget"]["approved_capex_paise"] == other["capex_budget_paise"]
    assert company.dashboard(project_id=str(uuid.uuid4())).status_code == 404


def test_a_category_says_what_it_does_not_narrow(company: Company) -> None:
    assert company.view()["not_by_category"] == []
    assert "budget" in company.dashboard(category="Cement").json()["not_by_category"]


def test_a_category_narrows_the_approvals(company: Company) -> None:
    """Only what is about a requisition, an award or an invoice of that category counts."""
    headers = company.person("procurement_officer")
    raiser = company.world.principal(headers)
    with tenant_session(org_id=company.org.id, org_kind=company.org.kind) as db:
        workflow.start(
            db,
            raiser,
            ladder="order",
            owner_module="quotations",
            subject_type="rfq",
            subject_id=str(uuid.uuid4()),
            amount_paise=1000,
        )

    whole = company.dashboard(headers=headers).json()["panels"]["approvals"]
    assert whole["by_ladder"]["order"]["open"] == 1
    cement = company.dashboard(headers=headers, category="Cement").json()["panels"]["approvals"]
    assert (cement["open"], cement["by_ladder"]) == (0, {})


def test_the_lists_need_the_permission_of_their_own_screen(company: Company) -> None:
    """The counts were always here; the lists name records, so they ask for more."""
    lists = {
        "requisitions.view_all": {"open_requisitions", "needed_soon", "requisition_stages"},
        "rfq.view_all": {"rfq_board", "to_compare"},
        "purchase_orders.view_all": {"orders_total", "to_receive", "late_orders"},
    }
    every = {name for names in lists.values() for name in names}
    assert not every & set(company.view()["panels"])
    for permission, names in lists.items():
        reader = company.person("super_admin", also=(permission,))
        found = company.dashboard(headers=reader, view="management").json()["panels"]
        assert every & set(found) == names, permission


# -- who may open them -------------------------------------------------------------------


def test_the_dashboard_needs_its_own_permission(company: Company) -> None:
    nobody = company.world.user(company.org, "projects.view_all")

    assert company.dashboard(headers=nobody).status_code == 403


def test_the_ceo_summary_is_not_the_dashboard_permission(company: Company) -> None:
    """The founder's matrix gives the CEO the summary and no Dashboard tick, and the other
    eight designations the Dashboard and not the summary. Each route checks its own."""
    ceo = company.world.user(company.org, "analytics.ceo_summary.view", "projects.view_all")
    manager = company.world.user(company.org, "analytics.dashboard.view", "projects.view_all")

    assert company.dashboard(headers=ceo).status_code == 403
    assert company.summary(headers=ceo).status_code == 200
    assert company.summary(headers=manager).status_code == 403
    assert company.dashboard(headers=manager).status_code == 200


def test_the_ceo_summary_narrows_to_one_project(company: Company) -> None:
    other = company.build(code=f"EPC-{uuid.uuid4().hex[:6].upper()}")
    first = company.plan["project_id"]

    both = company.ceo()
    only = company.world.client.get(
        f"{API}/ceo-summary", params={"project_id": first}, headers=company.headers
    ).json()

    assert {p["project_id"] for p in both["projects"]} == {first, other["project_id"]}
    assert [p["project_id"] for p in only["projects"]] == [first]
    assert {d["project_id"] for d in only["departments"]} == {first}
    assert only["headline"]["projects"] == 1
    assert (
        only["headline"]["approved_capex_paise"] * 2 == both["headline"]["approved_capex_paise"]
    ), "two projects with the same plan"
    assert both["executive"][0]["text"].startswith("2 projects with approved CAPEX of ")
    assert only["executive"][0]["text"].startswith("1 project with approved CAPEX of ")


def test_a_project_of_another_company_is_not_in_the_ceo_summary(
    company: Company, world: World
) -> None:
    for unknown in (Company(world).plan["project_id"], str(uuid.uuid4())):
        found = world.client.get(
            f"{API}/ceo-summary", params={"project_id": unknown}, headers=company.headers
        )
        assert found.status_code == 404


def test_a_company_that_has_not_licensed_the_dashboard_is_not_told_it_exists(
    world: World,
) -> None:
    org = world.org()
    headers = world.user(org, *PERMS)

    assert world.client.get(f"{API}/dashboard", headers=headers).status_code == 404
    assert world.client.get(f"{API}/ceo-summary", headers=headers).status_code == 404


def test_a_module_this_company_has_not_licensed_takes_its_figures_with_it(
    world: World,
) -> None:
    """A company that bought the dashboard and nothing else still gets the dashboard: a
    module that refuses the read because the company has not licensed it is a figure that
    is not there, not an error on the screen. `vendors` refuses exactly that way.
    """
    org = world.org()
    world.entitle(org, "analytics.dashboard")
    headers = world.user(org, *PERMS)

    dashboard = world.client.get(f"{API}/dashboard", headers=headers)
    summary = world.client.get(f"{API}/ceo-summary", headers=headers)

    assert dashboard.status_code == 200, dashboard.text
    assert summary.status_code == 200, summary.text
    assert "budget" not in dashboard.json()["panels"], "no plan, no budget panel"
    assert "vendors_registered" not in summary.json()["headline"]


def test_a_switched_off_dashboard_is_gone(company: Company) -> None:
    company.world.switch_off(company.org, "analytics.dashboard")

    assert company.dashboard().status_code == 404


def test_a_vendor_company_has_no_roll_up_of_its_customers_numbers(world: World) -> None:
    vendor = world.org(OrgKind.VENDOR)
    world.entitle(vendor, "analytics.dashboard")
    headers = world.user(vendor, *PERMS)

    assert world.client.get(f"{API}/dashboard", headers=headers).status_code == 403
    assert world.client.get(f"{API}/ceo-summary", headers=headers).status_code == 403


def test_the_screens_write_nothing(company: Company) -> None:
    for method in ("post", "put", "patch", "delete"):
        call = getattr(company.world.client, method)
        assert call(f"{API}/dashboard", headers=company.headers).status_code == 405


# -- the figures come from the modules that own them --------------------------------------


def test_the_budget_panel_is_the_plan_the_company_approved(company: Company) -> None:
    panels = company.view("management")["panels"]
    totals = company.wizard.totals()

    assert panels["budget"]["projects"] == 1
    assert panels["budget"]["approved_capex_paise"] == totals["capex_budget_paise"]
    assert panels["budget"]["tender_value_paise"] == totals["tender_value_paise"]
    assert panels["budget"]["planned_saving_paise"] == company.plan["planned_saving_paise"]


def test_a_project_nobody_has_ordered_against_claims_no_committed_value(
    company: Company,
) -> None:
    """Not a zero: zero committed reads as a decision to buy nothing."""
    row = company.view("management")["panels"]["by_project"][0]

    assert row["project_id"] == company.plan["project_id"]
    assert row["approved_capex_paise"] == company.plan["capex_budget_paise"]
    assert row["committed_paise"] is None
    assert row["orders"] is None
    assert row["capex_used_bp"] is None


def test_a_project_with_no_start_date_claims_no_elapsed_time(company: Company) -> None:
    dated = company.build(code=f"EPC-{uuid.uuid4().hex[:6].upper()}", start_date="2026-01-05")

    rows = {r["project_id"]: r for r in company.view("management")["panels"]["by_project"]}

    assert rows[company.plan["project_id"]]["elapsed_bp"] is None, "no start date, no percentage"
    assert isinstance(rows[dated["project_id"]]["elapsed_bp"], int)


def test_the_rfq_panel_counts_against_the_companys_own_minimum(company: Company) -> None:
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO organisation_settings (org_id, business_model, min_quotations)"
                " VALUES (:o, 'epc', 4)"
            ),
            {"o": company.org.id},
        )

    assert company.view("procurement")["panels"]["rfqs"]["min_quotations"] == 4


def test_the_department_scorecard_carries_the_allocation_and_what_was_raised(
    company: Company,
) -> None:
    rows = company.ceo()["departments"]

    assert sorted(r["name"] for r in rows) == ["Civil", "Mechanical"]
    assert sum(r["allocation_paise"] for r in rows) == company.plan["capex_budget_paise"]
    assert {r["capex_share_bp"] for r in rows} == {6000, 4000}
    assert all(r["requisitions_raised"] == 0 for r in rows), "nothing has been raised yet"


def test_somebody_sees_only_the_projects_they_are_on(company: Company) -> None:
    outsider = company.world.user(company.org, "analytics.dashboard.view")

    body = company.dashboard(headers=outsider, view="management").json()

    assert body["projects_in_scope"] == 0
    assert "by_project" not in body["panels"], "an empty table is not drawn"


# -- a module that is not installed --------------------------------------------------------


def test_a_module_that_is_not_installed_takes_its_panel_with_it(
    company: Company, without: Any
) -> None:
    without("po_counts", "po_committed", "po_listing")

    body = company.view("management")

    assert "purchase_orders" not in body["panels"]
    assert "committed" not in body["panels"]
    assert "po_counts" not in body["sources_wired"]
    assert body["panels"]["budget"], "the panels of the modules that are there still appear"


def test_the_committed_figure_is_not_quietly_replaced_by_something_else(
    company: Company, without: Any
) -> None:
    """With no order module there is no committed value, so the CEO's headline carries
    approved CAPEX and simply does not carry a commitment."""
    without("po_committed")

    headline = company.ceo()["headline"]

    assert headline["approved_capex_paise"] > 0
    assert "committed_paise" not in headline
    assert "committed_share_of_capex_bp" not in headline


def test_a_sentence_whose_figure_is_missing_is_not_written(company: Company, without: Any) -> None:
    with_plans = " ".join(line["text"] for line in company.ceo()["summary"])
    assert "approved CAPEX" in with_plans

    without("capex_plans")
    without_plans = " ".join(line["text"] for line in company.ceo()["summary"])

    assert "approved CAPEX" not in without_plans
    assert "0%" not in without_plans, "a missing figure is never a zero in a sentence"


def test_a_reader_name_that_does_not_exist_is_refused() -> None:
    with pytest.raises(ValueError):
        sources.register("spend_by_vendor", lambda: None)
    with pytest.raises(ValueError):
        sources.reader("spend_by_vendor")


def test_every_reader_the_roll_up_asks_for_is_wired_in_this_installation(
    company: Company,
) -> None:
    assert company.view("management")["sources_wired"] == list(sources.READERS)


# -- what cannot be shown, and why ---------------------------------------------------------


def test_every_absence_carries_a_reason_a_person_can_read(company: Company) -> None:
    named = company.view("management")["not_available"] + company.ceo()["not_available"]

    assert named
    for entry in named:
        assert entry["id"] in sources.ABSENT
        assert len(entry["reason"]) > 40, entry


def test_each_dashboard_names_the_figures_it_cannot_show(company: Company) -> None:
    def absent(view: str) -> set[str]:
        return {entry["id"] for entry in company.view(view)["not_available"]}

    assert {"actual_spend", "savings_achieved", "cycle_time"} <= absent("management")
    assert {"negotiations", "overdue_to_procure"} <= absent("procurement")
    assert {"stock_on_hand", "overdue_to_procure"} <= absent("engineering")
    assert {"invoices", "service_order_accrual"} <= absent("finance")


def test_spent_is_never_drawn_as_committed(company: Company) -> None:
    body = company.view("management")
    reasons = {entry["id"]: entry["reason"] for entry in body["not_available"]}

    assert "actual_spend" in reasons
    assert "committed" in reasons["actual_spend"]
    assert not any("spent" in key or "actual" in key for key in body["panels"])


def test_every_dashboard_shows_what_is_waiting_for_a_decision(company: Company) -> None:
    """O-11, answered 11 Dec 2026: the box belongs on every person's home page, so it is
    on all four dashboards, not only the manager's."""
    for name in service.VIEWS:
        body = company.view(name)

        assert "approvals" in body["panels"], name
        assert body["panels"]["approvals"]["open"] == 0, "nothing has been raised yet"
        assert body["panels"]["approvals"]["waiting_for_me"] == 0
        assert "pending_approvals" not in {e["id"] for e in body["not_available"]}, (
            "a figure that is shown is never also named as missing"
        )


def test_the_approvals_box_counts_and_does_not_name_an_approver(company: Company) -> None:
    """`workflow` publishes counts and values, not who holds each request, so the box
    carries no person."""
    box = company.view("management")["panels"]["approvals"]

    assert "scope" in box and "open_value_paise" in box
    assert not any("approver" in key or "holder" in key for key in box)
    assert box["waiting_on"] == {}, "designations and counts only"


def test_without_the_approval_engine_the_figure_is_named_again(
    company: Company, without: Any
) -> None:
    without("approvals", "approvals_mine")

    body = company.view("procurement")

    assert "approvals" not in body["panels"]
    reasons = {e["id"]: e["reason"] for e in body["not_available"]}
    assert "workflow" in reasons["pending_approvals"]
    assert "O-11" in reasons["pending_approvals"]


def test_the_dashboard_permission_alone_opens_no_other_modules_figures(company: Company) -> None:
    """Bills, stock and the rest are company-wide on their own screens. Each needs its own
    screen's permission here too, and the licence behind it."""
    closed = {
        "invoices.view": ("finance", {"spend", "invoices"}, "invoices.core"),
        "payables.view": ("finance", {"payables"}, "payables.ledger"),
        "service_orders.view": ("finance", {"service_orders"}, "service_orders.orders"),
        "inventory.view": ("engineering", {"stock"}, "inventory.core"),
        "negotiation.view": ("procurement", {"negotiations"}, "negotiation.core"),
    }
    world, every = company.world, {p for _, panels, _ in closed.values() for p in panels}
    capabilities = get_registry().closure({c for _, _, c in closed.values()})
    for permission, (view, _, _) in closed.items():
        reader = company.person("super_admin", also=(permission,))
        before = company.dashboard(headers=reader, view=view).json()
        assert not every & set(before["panels"]), "not licensed"
    world.entitle(company.org, *capabilities)
    for permission, (view, panels, _) in closed.items():
        assert not every & set(company.view(view)["panels"]), "licensed, not permitted"
        reader = company.person("super_admin", also=(permission,))
        body = company.dashboard(headers=reader, view=view).json()
        assert every & set(body["panels"]) == panels, permission


# -- the CEO summary -----------------------------------------------------------------------


def test_the_summary_is_deterministic_and_says_so(company: Company) -> None:
    body = company.ceo()

    assert body["method"] == "deterministic"
    assert body["summary"], "a company with an approved plan has something to say"
    for line in body["summary"]:
        assert line["method"] == "deterministic"
        assert line["text"].strip().endswith(".")


def test_the_summary_reads_the_figures_off_the_headline(company: Company) -> None:
    body = company.ceo()
    rupees = body["headline"]["approved_capex_paise"] // 100

    assert any(
        f"{rupees:,}".replace(",", "") in line["text"].replace(",", "") for line in body["summary"]
    ), body["summary"]


def test_the_summary_claims_a_planned_saving_and_never_an_achieved_one(
    company: Company,
) -> None:
    body = company.ceo()
    sentences = " ".join(line["text"] for line in body["summary"])

    assert "planned saving" in sentences
    assert "cannot be shown here" in sentences
    assert "savings_achieved" in {entry["id"] for entry in body["not_available"]}


def test_the_summary_says_what_is_waiting_for_a_decision(company: Company) -> None:
    body = company.ceo()

    assert body["headline"]["approvals_open"] == 0
    assert body["headline"]["approvals_waiting_for_me"] == 0
    assert any("waiting for a decision" in line["text"] for line in body["summary"])
    assert "pending_approvals" not in {e["id"] for e in body["not_available"]}


def test_the_headline_counts_the_tender_conditions_a_person_rated(company: Company) -> None:
    """The count is of human judgements. With nothing extracted or rated there is no count
    at all, rather than a reassuring zero."""
    headline = company.ceo()["headline"]

    assert "tender_conditions_high_risk" not in headline
    assert headline["projects"] == 1


# -- the start page ------------------------------------------------------------------------


def test_the_start_page_shows_only_the_steps_a_person_may_open(company: Company) -> None:
    def steps(headers: Any) -> set[str]:
        answer = company.world.client.get("/api/v1/analytics/start", headers=headers)
        assert answer.status_code == 200, answer.text
        return set(answer.json()["steps"])

    nothing = steps(company.person("store_manager"))
    some = steps(company.person("store_manager", also=("requisitions.view",)))

    assert "payables" not in nothing and "orders" not in nothing
    assert "requisitions" in some


def test_what_else_needs_the_ceo_is_read_off_the_figures() -> None:
    from app.modules.analytics.service import _also_attention

    row = {"project_id": "p1", "code": "EPC-1", "approved_capex_paise": 100}
    row |= {"committed_paise": 150, "ld_exposure_paise": None, "tender_conditions": None}
    figures = {"bills_overdue": 1, "bills_overdue_paise": 5_00, "stock_low_or_finished": 2}
    found = _also_attention([row], figures)
    assert [(x["severity"], x["page"]) for x in found] == [
        ("high", "budget"),
        ("high", "payables"),
        ("medium", "inventory"),
    ]
    assert found[2]["text"] == "2 stock lines low or finished."
    assert _also_attention([{**row, "committed_paise": 50}], {}) == []
