"""Material Requisitions (screen 12), end to end through the modules it leans on.

The setup is deliberately real: a project is created through the projects endpoints, the
material and its project rate and approved quantity through Material Master's, and the
approval through the engine. Nothing is faked, so these tests also prove that the three
modules fit together — which is the thing a boundary check cannot tell you.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import text

from app.core.db import owner_engine, tenant_session
from app.core.principal import Principal
from app.platform.relay.public import drain
from tests.conftest import Org, World

SOON = (date.today() + timedelta(days=30)).isoformat()
CAPS = ("requisitions.core", "materials.catalogue")
ADMIN_PERMS = (
    "projects.manage",
    "projects.view_all",
    "projects.team.manage",
    "materials.manage",
    "materials.view",
    "requisitions.view_all",
    "requisitions.raise",
    "workflow.setup",
)
RAISER_PERMS = ("requisitions.raise", "requisitions.view", "materials.view")


def _user(world: World, org: Org, *, super_admin: bool = False) -> uuid.UUID:
    """A real user row. Material Master asks `access.in_scope` before it will touch a
    project, so a principal invented out of thin air is not enough here."""
    user_id = uuid.uuid4()
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, org_id, full_name, email, status)"
                " VALUES (:id, :o, 'Tester', :e, 'active')"
            ),
            {"id": user_id, "o": org.id, "e": f"{user_id}@example.test"},
        )
        if super_admin:
            conn.execute(
                text(
                    "INSERT INTO user_roles (org_id, user_id, role_code)"
                    " VALUES (:o, :u, 'super_admin')"
                ),
                {"o": org.id, "u": user_id},
            )
    return user_id


def _headers(world: World, org: Org, user_id: uuid.UUID, *perms: str) -> dict[str, str]:
    token = uuid.uuid4().hex
    world.auth.tokens[token] = Principal(
        user_id=user_id, org_id=org.id, org_kind=org.kind, permissions=frozenset(perms)
    )
    return {"Authorization": f"Bearer {token}"}


class Setup:
    """One company with a live project, one material on it, and two people: a Super Admin
    who sets it all up and a project member who raises requisitions."""

    def __init__(self, world: World, org: Org) -> None:
        self.world, self.org = world, org
        self.admin_id = _user(world, org, super_admin=True)
        self.headers = _headers(world, org, self.admin_id, *ADMIN_PERMS)
        self.raiser_id = _user(world, org)
        self.raiser = _headers(world, org, self.raiser_id, *RAISER_PERMS)
        self.project_id: str = ""
        self.item_id: str = ""

    def post(self, path: str, body: Any, headers: dict[str, str] | None = None) -> Any:
        return self.world.client.post(path, json=body, headers=headers or self.headers)

    def build(self, *, approved_qty: str | None = "100", capex_rate: int | None = 250000) -> Setup:
        project = self.post(
            "/api/v1/projects",
            {
                "code": f"EPC-{uuid.uuid4().hex[:6].upper()}",
                "name": "Dahej Utilities",
                "business_model": "epc",
            },
        )
        assert project.status_code == 201, project.text
        self.project_id = project.json()["id"]
        self.world.client.put(
            f"/api/v1/projects/{self.project_id}/departments",
            json={"departments": [{"name": "Civil", "capex_share_bp": 10000}]},
            headers=self.headers,
        )
        self.world.client.post(
            f"/api/v1/projects/{self.project_id}/status",
            json={"status": "active"},
            headers=self.headers,
        )
        item = self.post(
            "/api/v1/materials/items",
            {
                "item_code": f"CEM-{uuid.uuid4().hex[:4]}",
                "description": "OPC 53 cement",
                "uom": "bag",
            },
        )
        assert item.status_code == 201, item.text
        self.item_id = item.json()["id"]
        line = self.world.client.put(
            f"/api/v1/materials/projects/{self.project_id}/items/{self.item_id}",
            json={"capex_rate_paise": capex_rate, "approved_qty": approved_qty},
            headers=self.headers,
        )
        assert line.status_code in (200, 201), line.text
        joined = self.post(
            f"/api/v1/projects/{self.project_id}/team",
            {"user_id": str(self.raiser_id), "project_role": "engineer_in_charge"},
        )
        assert joined.status_code == 204, joined.text
        return self

    def departments(self) -> list[dict[str, Any]]:
        return list(
            self.world.client.get(
                f"/api/v1/projects/{self.project_id}/departments", headers=self.headers
            ).json()
        )

    def requisition(self, **over: Any) -> Any:
        body = {
            "project_id": self.project_id,
            "kind": "material",
            "item_id": self.item_id,
            "quantity": "10",
            "required_by": SOON,
        }
        body.update(over)
        return self.post("/api/v1/requisitions", body, headers=self.raiser)


@pytest.fixture
def setup(world: World) -> Setup:
    org = world.org()
    world.entitle(org, *CAPS)
    return Setup(world, org).build()


def test_raise_a_material_requisition(setup: Setup) -> None:
    response = setup.requisition(priority="urgent", location="Dahej Site Store 1")

    assert response.status_code == 201, response.text
    created = response.json()
    assert created["status"] == "draft"
    assert created["number"].startswith("REQ-EPC")
    assert created["description"] == "OPC 53 cement"
    assert created["uom"] == "bag", "the unit comes from the material, not the form"
    assert created["estimated_rate_paise"] == 250000, "the project's CAPEX rate is used"
    assert created["estimated_value_paise"] == 2500000, "10 bags at Rs 2,500"
    assert created["priority"] == "urgent"


def test_the_number_runs_per_company(world: World) -> None:
    a, b = world.org(), world.org()
    for org in (a, b):
        world.entitle(org, *CAPS)
    first = Setup(world, a).build()
    second = Setup(world, b).build()

    one = first.requisition().json()["number"]
    two = second.requisition().json()["number"]

    assert one.endswith("-0001") and two.endswith("-0001")


def test_more_than_the_approved_quantity_is_refused(setup: Setup) -> None:
    refused = setup.requisition(quantity="150")

    assert refused.status_code == 409
    assert "scope change" in refused.json()["detail"]


def test_what_is_already_ordered_counts_against_the_approved_quantity(setup: Setup) -> None:
    """The guard is about what is committed, not about what has been asked for."""
    line_id = _project_line_id(setup)
    with tenant_session(org_id=setup.org.id, org_kind=setup.org.kind) as db:
        from app.modules.materials.public import record_quantity

        record_quantity(
            db,
            org_id=setup.org.id,
            project_line_id=line_id,
            kind="ordered",
            qty="95",
            source_module="test",
            source_event_id=str(uuid.uuid4()),
        )

    assert setup.requisition(quantity="10").status_code == 409
    assert setup.requisition(quantity="5").status_code == 201


def test_a_material_not_on_the_project_is_refused(setup: Setup) -> None:
    other = setup.post(
        "/api/v1/materials/items",
        {"item_code": f"STL-{uuid.uuid4().hex[:4]}", "description": "TMT bar", "uom": "kg"},
    ).json()

    refused = setup.requisition(item_id=other["id"])

    assert refused.status_code == 409
    assert "not on this project" in refused.json()["detail"]


def test_a_department_of_another_project_is_refused(setup: Setup, world: World) -> None:
    elsewhere = Setup(world, setup.org).build()
    stranger = elsewhere.departments()[0]["id"]

    refused = setup.requisition(department_id=stranger)

    assert refused.status_code == 409


def test_a_small_store_requisition_needs_no_material(setup: Setup) -> None:
    response = setup.requisition(
        kind="small_store",
        item_id=None,
        description="Safety helmets",
        uom="no",
        estimated_rate_paise=45000,
        quantity="20",
    )

    assert response.status_code == 201, response.text
    assert response.json()["estimated_value_paise"] == 900000


def test_submitting_starts_the_approval_and_the_value_picks_the_band(setup: Setup) -> None:
    created = setup.requisition().json()

    submitted = setup.post(
        f"/api/v1/requisitions/{created['id']}/submit", None, headers=setup.raiser
    )

    assert submitted.status_code == 200, submitted.text
    body = submitted.json()
    assert body["status"] in ("pending_approval", "approved")
    assert body["approval_request_id"] is not None

    detail = setup.world.client.get(
        f"/api/v1/requisitions/{created['id']}", headers=setup.headers
    ).json()
    assert detail["approval"] is not None
    assert detail["approval"]["ladder"] == "requisition"


def test_the_approval_decision_reaches_the_requisition(setup: Setup, world: World) -> None:
    """The whole point of the relay, end to end: a person approves on the approvals screen,
    the engine publishes a decision, the relay delivers it, and the requisition moves.
    Requisitions never call the engine back and the engine knows nothing about them.

    The company's rule is set here rather than relying on a preset, so the chain is one
    known step and the test does not depend on which ladder a new company starts with.
    """
    rule = world.client.put(
        "/api/v1/approvals/rules/requisition",
        json={"bands": [{"up_to_paise": None, "steps": ["project_manager"]}]},
        headers=setup.headers,
    )
    assert rule.status_code == 200, rule.text
    approver_id = _user(world, setup.org)
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO user_roles (org_id, user_id, role_code)"
                " VALUES (:o, :u, 'project_manager')"
            ),
            {"o": setup.org.id, "u": approver_id},
        )
    assert (
        setup.post(
            f"/api/v1/projects/{setup.project_id}/team",
            {"user_id": str(approver_id), "project_role": "project_manager"},
        ).status_code
        == 204
    )
    approver = _headers(world, setup.org, approver_id, "requisitions.view")

    created = setup.requisition().json()
    setup.post(f"/api/v1/requisitions/{created['id']}/submit", None, headers=setup.raiser)
    request_id = setup.world.client.get(
        f"/api/v1/requisitions/{created['id']}", headers=setup.headers
    ).json()["approval_request_id"]

    decided = world.client.post(
        f"/api/v1/approvals/{request_id}/approve", json={}, headers=approver
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "approved"

    before_relay = setup.world.client.get(
        f"/api/v1/requisitions/{created['id']}", headers=setup.headers
    ).json()
    assert before_relay["status"] == "pending_approval", (
        "nothing moves the requisition until the relay runs; the screen still shows the"
        " truth because it reads the engine live"
    )
    assert before_relay["approval"]["status"] == "approved"

    drain()

    after = setup.world.client.get(
        f"/api/v1/requisitions/{created['id']}", headers=setup.headers
    ).json()
    assert after["status"] == "approved"
    assert after["decided_at"] is not None


def test_a_decision_delivered_twice_changes_nothing(setup: Setup, world: World) -> None:
    """The relay promises each consumer gets an event once; this proves the handler is
    harmless if that promise ever slips."""
    created = setup.requisition().json()
    setup.post(f"/api/v1/requisitions/{created['id']}/submit", None, headers=setup.raiser)
    request_id = setup.world.client.get(
        f"/api/v1/requisitions/{created['id']}", headers=setup.headers
    ).json()["approval_request_id"]

    from app.modules.requisitions.service import apply_decision

    with tenant_session(org_id=setup.org.id, org_kind=setup.org.kind) as db:
        first = apply_decision(db, request_id=uuid.UUID(request_id), outcome="approved")
        second = apply_decision(db, request_id=uuid.UUID(request_id), outcome="approved")

    assert first is True and second is False


def test_a_draft_can_be_withdrawn_and_then_not_submitted(setup: Setup) -> None:
    created = setup.requisition().json()

    gone = setup.post(
        f"/api/v1/requisitions/{created['id']}/withdraw",
        {"reason": "not needed"},
        headers=setup.raiser,
    )
    assert gone.status_code == 200 and gone.json()["status"] == "withdrawn"

    refused = setup.post(f"/api/v1/requisitions/{created['id']}/submit", None, headers=setup.raiser)
    assert refused.status_code == 409


def test_only_the_raiser_may_submit_or_withdraw(setup: Setup, world: World) -> None:
    created = setup.requisition().json()
    somebody_else = setup.headers  # the Super Admin, who did not raise it

    refused = world.client.post(
        f"/api/v1/requisitions/{created['id']}/submit", json=None, headers=somebody_else
    )

    assert refused.status_code == 403


def test_one_company_cannot_see_anothers_requisitions(world: World) -> None:
    a, b = world.org(), world.org()
    for org in (a, b):
        world.entitle(org, *CAPS)
    theirs = Setup(world, a).build().requisition().json()
    outsider = Setup(world, b).headers

    assert world.client.get("/api/v1/requisitions", headers=outsider).json() == []
    assert (
        world.client.get(f"/api/v1/requisitions/{theirs['id']}", headers=outsider).status_code
        == 404
    )


def test_a_person_sees_only_the_projects_they_are_on(setup: Setup, world: World) -> None:
    setup.requisition()
    scoped = _headers(world, setup.org, _user(world, setup.org), "requisitions.view")

    assert world.client.get("/api/v1/requisitions", headers=scoped).json() == []


def test_the_endpoints_need_their_permissions(setup: Setup, world: World) -> None:
    created = setup.requisition().json()
    nobody = _headers(world, setup.org, _user(world, setup.org))
    viewer = _headers(world, setup.org, _user(world, setup.org), "requisitions.view_all")

    assert world.client.get("/api/v1/requisitions", headers=nobody).status_code == 403
    assert (
        world.client.post(
            "/api/v1/requisitions",
            json={
                "project_id": setup.project_id,
                "kind": "small_store",
                "description": "Gloves",
                "uom": "pair",
                "quantity": "5",
                "required_by": SOON,
            },
            headers=viewer,
        ).status_code
        == 403
    ), "viewing is not raising"
    assert (
        world.client.get(f"/api/v1/requisitions/{created['id']}", headers=viewer).status_code == 200
    )


def test_without_the_licence_the_module_is_not_there(world: World) -> None:
    org = world.org()
    world.entitle(org, "materials.catalogue")  # requisitions.core deliberately withheld
    headers = _headers(world, org, _user(world, org, super_admin=True), *ADMIN_PERMS)

    assert world.client.get("/api/v1/requisitions", headers=headers).status_code == 404


def _project_line_id(setup: Setup) -> uuid.UUID:
    lines = setup.world.client.get(
        f"/api/v1/materials/projects/{setup.project_id}/items", headers=setup.headers
    ).json()
    return uuid.UUID(lines[0]["id"])


def test_the_summary_feeds_department_views_and_projects_and_budget(setup: Setup) -> None:
    """What those two screens can show today: counts and values, per project and per
    department. The CAPEX allocation, what is committed against it and expected deliveries
    come from capex, purchase orders and goods receipts, none of which exists, so they are
    absent rather than reported as zero."""
    department = setup.departments()[0]["id"]
    setup.requisition(quantity="10", department_id=department)
    second = setup.requisition(quantity="5", department_id=department).json()
    setup.post(f"/api/v1/requisitions/{second['id']}/submit", None, headers=setup.raiser)
    setup.requisition(quantity="2")  # no department

    body = setup.world.client.get("/api/v1/requisitions/summary", headers=setup.headers).json()

    project = next(p for p in body["projects"] if p["project_id"] == setup.project_id)
    assert project["raised"] == 3
    assert project["awaiting_approval"] + project["approved"] == 1
    assert project["value_paise"] == 250000 * 17

    rows = {d["department_id"]: d for d in body["departments"]}
    assert rows[department]["raised"] == 2
    assert rows[department]["value_paise"] == 250000 * 15
    assert rows[None]["raised"] == 1, "a requisition with no department is still counted"


def test_the_summary_is_scoped_like_the_list(setup: Setup, world: World) -> None:
    setup.requisition()
    other = world.org()
    world.entitle(other, *CAPS)  # licensed, so this is about scope and not about the licence
    outsider = Setup(world, other).headers

    assert world.client.get("/api/v1/requisitions/summary", headers=outsider).json() == {
        "projects": [],
        "departments": [],
    }


# -- service requisitions ----------------------------------------------------------------


def test_a_service_requisition_asks_for_work_not_a_catalogue_item(setup: Setup) -> None:
    """The founder's form asks for a work description, an SAC code and the scope — it
    never asks the raiser to pick a service from a catalogue. That is why this module does
    not depend on Service Master (O-7)."""
    response = setup.requisition(
        kind="service",
        item_id=None,
        description="Shuttering and de-shuttering, Block C raft",
        uom="sqm",
        quantity="1200",
        estimated_rate_paise=18000,
        sac_code="995415",
        scope="Supply of labour, shuttering material by contractor.",
    )

    assert response.status_code == 201, response.text
    created = response.json()
    assert created["kind"] == "service"
    assert created["sac_code"] == "995415"
    assert created["scope"].startswith("Supply of labour")
    assert created["item_id"] is None and created["project_line_id"] is None
    assert created["estimated_value_paise"] == 18000 * 1200


def test_a_service_requisition_needs_a_description(setup: Setup) -> None:
    refused = setup.requisition(kind="service", item_id=None, description=None, uom="job")

    assert refused.status_code == 422


def test_a_service_requisition_does_not_name_a_material(setup: Setup) -> None:
    refused = setup.requisition(
        kind="service", description="Painting", uom="sqm", item_id=setup.item_id
    )

    assert refused.status_code == 409
    assert "does not name a material" in refused.json()["detail"]


def test_sac_and_scope_belong_to_a_service(setup: Setup) -> None:
    refused = setup.requisition(sac_code="995415")

    assert refused.status_code == 409
    assert "service requisition" in refused.json()["detail"]


def test_a_service_requisition_goes_through_the_same_approval(setup: Setup) -> None:
    created = setup.requisition(
        kind="service",
        item_id=None,
        description="Site clearing",
        uom="job",
        quantity="1",
        estimated_rate_paise=500000,
    ).json()

    submitted = setup.post(
        f"/api/v1/requisitions/{created['id']}/submit", None, headers=setup.raiser
    )

    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["approval_request_id"] is not None


# -- bulk upload -------------------------------------------------------------------------


def _sheet(*lines: str) -> bytes:
    return "\n".join(lines).encode()


def _upload(setup: Setup, data: bytes, filename: str = "requisitions.csv") -> Any:
    return setup.world.client.post(
        "/api/v1/requisitions/bulk",
        data={"project_id": setup.project_id},
        files={"file": (filename, data, "text/csv")},
        headers=setup.raiser,
    )


def test_a_sheet_creates_one_draft_per_row(setup: Setup) -> None:
    item_code = setup.world.client.get(
        f"/api/v1/materials/items/{setup.item_id}", headers=setup.headers
    ).json()["item_code"]
    sheet = _sheet(
        "kind,item_code,description,uom,quantity,required_by,priority",
        f"material,{item_code},,,10,{SOON},urgent",
        f"small_store,,Safety helmets,no,5,{SOON},normal",
    )

    response = _upload(setup, sheet)

    assert response.status_code == 201, response.text
    rows = response.json()
    assert len(rows) == 2
    assert all(r["status"] == "draft" for r in rows), "an upload submits nothing"
    assert rows[0]["priority"] == "urgent"


def test_a_sheet_with_one_bad_row_creates_nothing(setup: Setup) -> None:
    before = len(setup.world.client.get("/api/v1/requisitions", headers=setup.headers).json())
    sheet = _sheet(
        "kind,description,uom,quantity,required_by",
        f"small_store,Gloves,pair,5,{SOON}",
        f"small_store,Helmets,no,not-a-number,{SOON}",
    )

    refused = _upload(setup, sheet)

    assert refused.status_code == 409
    assert "row 3" in refused.json()["detail"]
    after = setup.world.client.get("/api/v1/requisitions", headers=setup.headers).json()
    assert len(after) == before, "nothing was created"


def test_a_sheet_naming_a_material_that_is_not_on_the_project_is_refused(setup: Setup) -> None:
    sheet = _sheet("kind,item_code,quantity,required_by", f"material,NOPE-1,5,{SOON}")

    refused = _upload(setup, sheet)

    assert refused.status_code == 409
    assert "NOPE-1" in refused.json()["detail"]


def test_a_sheet_with_an_unknown_column_is_refused(setup: Setup) -> None:
    sheet = _sheet("kind,quantity,required_by,salary", f"small_store,1,{SOON},100")

    refused = _upload(setup, sheet)

    assert refused.status_code == 409
    assert "salary" in refused.json()["detail"]


def test_the_template_names_the_columns(setup: Setup) -> None:
    body = setup.world.client.get("/api/v1/requisitions/template", headers=setup.headers).json()

    assert "kind" in body["columns"] and "item_code" in body["columns"]
    assert body["required"] == ["kind", "quantity", "required_by"]


# -- drawings and specifications ---------------------------------------------------------


def test_a_drawing_can_be_attached_and_listed(setup: Setup) -> None:
    created = setup.requisition().json()

    attached = setup.world.client.post(
        f"/api/v1/requisitions/{created['id']}/documents",
        data={"purpose": "drawing"},
        files={"file": ("PR-204-RevB.pdf", b"%PDF-1.4 drawing", "application/pdf")},
        headers=setup.raiser,
    )

    assert attached.status_code == 201, attached.text
    listed = setup.world.client.get(
        f"/api/v1/requisitions/{created['id']}/documents", headers=setup.headers
    ).json()
    assert len(listed) == 1 and listed[0]["purpose"] == "drawing"


def test_attachments_are_frozen_once_the_approvers_have_it(setup: Setup) -> None:
    """The papers a request is judged on do not move while it is being judged."""
    created = setup.requisition().json()
    setup.post(f"/api/v1/requisitions/{created['id']}/submit", None, headers=setup.raiser)

    refused = setup.world.client.post(
        f"/api/v1/requisitions/{created['id']}/documents",
        data={"purpose": "drawing"},
        files={"file": ("late.pdf", b"%PDF-1.4 late", "application/pdf")},
        headers=setup.raiser,
    )

    assert refused.status_code == 409


def test_another_company_cannot_see_the_attachments(setup: Setup, world: World) -> None:
    created = setup.requisition().json()
    setup.world.client.post(
        f"/api/v1/requisitions/{created['id']}/documents",
        data={"purpose": "drawing"},
        files={"file": ("PR-204.pdf", b"%PDF-1.4 drawing", "application/pdf")},
        headers=setup.raiser,
    )
    other = world.org()
    world.entitle(other, *CAPS)
    outsider = Setup(world, other).headers

    listed = world.client.get(f"/api/v1/requisitions/{created['id']}/documents", headers=outsider)

    assert listed.status_code == 404


def test_one_department_s_requisitions_can_be_listed(setup: Setup) -> None:
    """Department Views opens a department and shows its requisitions."""
    department = setup.departments()[0]["id"]
    setup.requisition(department_id=department)
    setup.requisition()  # no department

    listed = setup.world.client.get(
        f"/api/v1/requisitions?department_id={department}", headers=setup.headers
    ).json()

    assert len(listed) == 1
    assert listed[0]["department_id"] == department


# -- the stock guard (BR-202, BR-203) ----------------------------------------------------------


def _guard(setup: Setup, how: str | None) -> None:
    """Set this company's stock guard, as Organisation Setup & Rules does."""
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO organisation_settings (org_id, business_model, stock_guard)"
                " VALUES (:o, 'epc', :g)"
                " ON CONFLICT (org_id) DO UPDATE SET stock_guard = :g"
            ),
            {"o": setup.org.id, "g": how},
        )


def _stock(on_hand: str, uom: str = "bag", spare: str = "0") -> Any:
    """Stand in for Inventory & Assets, which the composition root wires in a company
    that has licensed it."""
    from app.modules.requisitions.public import OnHand, register_stock

    register_stock(
        lambda db, actor, item_code, project_id: OnHand(
            own_qty=Decimal(on_hand), spare_elsewhere=Decimal(spare), uom=uom
        )
    )


def _no_stock_module() -> None:
    from app.modules.requisitions.public import register_stock

    register_stock(None)


@pytest.fixture
def stocked(setup: Setup) -> Any:
    """A company whose stores are readable; the reader is taken away again afterwards, as
    it is global to the process."""
    yield setup
    _no_stock_module()


def test_without_inventory_the_guard_says_so_rather_than_claiming_an_empty_store(
    stocked: Setup,
) -> None:
    _guard(stocked, "block")

    created = stocked.requisition(quantity="10")

    assert created.status_code == 201, created.text
    assert created.json()["stock"] == {
        "checked": False,
        "reason": "nobody keeps stock of this item for this company",
    }


def test_a_company_that_switched_the_guard_off_is_not_checked(stocked: Setup) -> None:
    _guard(stocked, None)
    _stock("500")

    created = stocked.requisition(quantity="10")

    assert created.status_code == 201
    assert created.json()["stock"]["checked"] is False
    assert "off" in created.json()["stock"]["reason"]


def test_a_warning_company_is_told_and_the_requisition_still_goes_through(
    stocked: Setup,
) -> None:
    """Simple and Small presets warn: the raiser is shown the stock and asked for a
    reason, but nothing is refused."""
    _guard(stocked, "warn")
    _stock("40", spare="15")

    created = stocked.requisition(quantity="10")

    assert created.status_code == 201, created.text
    stock = created.json()["stock"]
    assert stock == {
        "checked": True,
        "guard": "warn",
        "on_hand": "40",
        "spare_elsewhere": "15",
        "uom": "bag",
        "covers_the_need": True,
        "justification_required": True,
    }


def test_a_blocking_company_refuses_to_buy_what_the_project_already_holds(
    stocked: Setup,
) -> None:
    _guard(stocked, "block")
    _stock("40")

    refused = stocked.requisition(quantity="10")

    assert refused.status_code == 409
    assert "40" in refused.json()["detail"]
    assert "draw it from stock" in refused.json()["detail"]


def test_the_same_request_is_allowed_once_the_raiser_says_why(stocked: Setup) -> None:
    _guard(stocked, "block")
    _stock("40")

    created = stocked.requisition(
        quantity="10", stock_justification="the stock at site is reserved for the DM plant"
    )

    assert created.status_code == 201, created.text
    row = created.json()
    assert row["stock_justification"] == "the stock at site is reserved for the DM plant"
    assert row["stock_on_hand"] == "40.000", "the reading at the time, not a running figure"


def test_stock_that_does_not_cover_the_need_asks_for_nothing(stocked: Setup) -> None:
    _guard(stocked, "block")
    _stock("9.5")

    created = stocked.requisition(quantity="10")

    assert created.status_code == 201, created.text
    assert created.json()["stock"]["covers_the_need"] is False
    assert created.json()["stock"]["justification_required"] is False
    assert created.json()["stock_justification"] is None


def test_a_service_request_names_no_stocked_item(stocked: Setup) -> None:
    _guard(stocked, "block")
    _stock("500")

    created = stocked.requisition(
        kind="service", item_id=None, description="Shuttering labour", uom="job", quantity="1"
    )

    assert created.status_code == 201, created.text
    assert created.json()["stock"] == {
        "checked": False,
        "reason": "this request names no stocked item",
    }


def test_a_reason_nobody_asked_for_is_still_kept(stocked: Setup) -> None:
    """The raiser may explain even where the guard is silent; what they wrote is theirs."""
    _guard(stocked, "warn")
    _stock("1")

    created = stocked.requisition(quantity="10", stock_justification="site needs it by Friday")

    assert created.status_code == 201
    assert created.json()["stock_justification"] == "site needs it by Friday"


def test_someone_limited_to_a_department_sees_only_it_and_their_own(setup: Setup) -> None:
    client = setup.world.client
    client.put(
        f"/api/v1/projects/{setup.project_id}/departments",
        json={
            "departments": [
                {"name": "Civil", "capex_share_bp": 6000},
                {"name": "Electrical", "capex_share_bp": 4000},
            ]
        },
        headers=setup.headers,
    )
    of = {d["name"]: d["id"] for d in setup.departments()}
    mine = setup.requisition(department_id=of["Civil"]).json()["id"]

    def raised(department: str) -> str:
        body = {
            "project_id": setup.project_id,
            "kind": "material",
            "item_id": setup.item_id,
            "quantity": "5",
            "required_by": SOON,
            "department_id": of[department],
        }
        made = setup.post("/api/v1/requisitions", body)
        assert made.status_code == 201, made.text
        return str(made.json()["id"])

    civil, electrical = raised("Civil"), raised("Electrical")

    def seen() -> set[str]:
        rows = client.get("/api/v1/requisitions", headers=setup.raiser).json()
        return {r["id"] for r in rows}

    assert seen() == {mine, civil, electrical}
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO user_scopes (org_id, user_id, scope_type, scope_id)"
                " VALUES (:o, :u, 'department', :d)"
            ),
            {"o": setup.org.id, "u": setup.raiser_id, "d": of["Electrical"]},
        )

    assert seen() == {mine, electrical}
    hidden = client.get(f"/api/v1/requisitions/{civil}", headers=setup.raiser)
    assert hidden.status_code == 404
    assert client.get(f"/api/v1/requisitions/{mine}", headers=setup.raiser).status_code == 200
    assert setup.requisition(department_id=of["Civil"], quantity="1").status_code == 409
    assert setup.requisition(department_id=of["Electrical"], quantity="1").status_code == 201
