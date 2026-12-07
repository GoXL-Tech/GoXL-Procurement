"""The Project Teams screen (screen 8), read side.

The team itself belongs to Ayush's `projects` module; this screen reads it and adds what
the prototype shows next to each person: their name, whether their account is active, every
role they hold on this project, and which other projects they are on. The tests below also
cover the assignment and removal that already exist, because the screen depends on them.

The rules under test are the founder's: screen 8 is **Super Admin only**
(`role-screen-access.md`), an employee still sees exactly the projects they are assigned to
through `projects` (JM p.17-18), and one company never sees another's people.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind, Principal
from app.main import wire_project_stores
from app.platform.project_teams import service
from app.platform.project_teams.public import (
    store_directory_available,
    unregister_store_directory,
)
from tests.access_harness import Acx, Buyer
from tests.conftest import Org, World
from tests.test_service_order_links import project as make_project
from tests.test_service_orders import licence

API = "/api/v1"
TEAMS = f"{API}/project-teams"
PROJECTS = f"{API}/projects"

PROJECT = {
    "code": "EPC-001",
    "name": "Dahej Petrochemical Utilities Complex",
    "business_model": "epc",
    "client": "Gujarat Polymers & Chemicals Ltd",
    "contract_value_paise": 100_000_000_000,
    "duration_months": 18,
    "start_date": "2026-01-05",
    "state": "Gujarat",
    "location": "Dahej SEZ, Bharuch",
}


def _user_row(org: Org, name: str = "Member", status: str = "active") -> uuid.UUID:
    """A real user row: a project member must be a user of the same company."""
    user_id = uuid.uuid4()
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, org_id, full_name, email, status)"
                " VALUES (:id, :org, :n, :e, :s)"
            ),
            {
                "id": user_id,
                "org": org.id,
                "n": name,
                "e": f"{user_id}@example.test",
                "s": status,
            },
        )
    return user_id


def _disable(user_id: uuid.UUID) -> None:
    with owner_engine().begin() as conn:
        conn.execute(text("UPDATE users SET status = 'disabled' WHERE id = :u"), {"u": user_id})


def _grant_super_admin(org: Org, user_id: uuid.UUID) -> None:
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO user_roles (org_id, user_id, role_code) VALUES (:o, :u, 'super_admin')"
            ),
            {"o": org.id, "u": user_id},
        )


def _super_admin(world: World, org: Org) -> dict[str, str]:
    """Headers for a real Super Admin of the company: screen 8 is theirs alone."""
    user_id = _user_row(org, "Super Admin")
    _grant_super_admin(org, user_id)
    return _acting_as(world, org, user_id, "projects.view_all", "projects.team.manage")


def _acting_as(world: World, org: Org, user_id: uuid.UUID, *permissions: str) -> dict[str, str]:
    token = uuid.uuid4().hex
    world.auth.tokens[token] = Principal(
        user_id=user_id,
        org_id=org.id,
        org_kind=org.kind,
        permissions=frozenset(permissions),
    )
    return {"Authorization": f"Bearer {token}"}


def _create(world: World, org: Org, **over: Any) -> dict[str, Any]:
    headers = world.user(org, "projects.manage", "projects.view_all")
    response = world.client.post(PROJECTS, json={**PROJECT, **over}, headers=headers)
    assert response.status_code == 201, response.text
    return dict(response.json())


def _assign(
    world: World, org: Org, project_id: str, user_id: uuid.UUID, role: str = "project_manager"
) -> None:
    """Through the existing endpoint: this screen writes nothing of its own."""
    headers = world.user(org, "projects.team.manage", "projects.view_all")
    response = world.client.post(
        f"{PROJECTS}/{project_id}/team",
        json={"user_id": str(user_id), "project_role": role},
        headers=headers,
    )
    assert response.status_code == 204, response.text


def _team(world: World, project_id: str, headers: dict[str, str]) -> Any:
    return world.client.get(f"{TEAMS}/{project_id}", headers=headers)


# -- what the screen shows ---------------------------------------------------------------


def test_the_panel_shows_each_person_their_roles_and_their_status(world: World) -> None:
    org = world.org()
    project = _create(world, org)
    manager = _user_row(org, "Rukmini Deshpande")
    engineer = _user_row(org, "Satish Vernekar")
    _assign(world, org, project["id"], manager, "project_manager")
    _assign(world, org, project["id"], engineer, "engineer_in_charge")

    body = _team(world, project["id"], _super_admin(world, org)).json()
    assert body["project"]["code"] == "EPC-001"
    assert body["project"]["status"] == "draft"
    assert (body["members_total"], body["members_active"]) == (2, 2)
    names = [m["full_name"] for m in body["members"]]
    assert names == ["Rukmini Deshpande", "Satish Vernekar"]
    roles = {m["full_name"]: [r["project_role"] for r in m["roles"]] for m in body["members"]}
    assert roles == {
        "Rukmini Deshpande": ["project_manager"],
        "Satish Vernekar": ["engineer_in_charge"],
    }
    assert all(m["status"] == "active" and m["active"] is True for m in body["members"])
    assert all(m["roles"][0]["assigned_at"] for m in body["members"])


def test_one_person_with_two_roles_appears_once(world: World) -> None:
    org = world.org()
    project = _create(world, org)
    both = _user_row(org, "Ambika Rautela")
    _assign(world, org, project["id"], both, "project_manager")
    _assign(world, org, project["id"], both, "engineer_in_charge")

    body = _team(world, project["id"], _super_admin(world, org)).json()
    assert body["members_total"] == 1
    assert sorted(r["project_role"] for r in body["members"][0]["roles"]) == [
        "engineer_in_charge",
        "project_manager",
    ]


def test_a_disabled_person_still_shows_on_the_team_but_as_inactive(world: World) -> None:
    """Someone whose account is switched off stays visible, so the screen can show it."""
    org = world.org()
    project = _create(world, org)
    member = _user_row(org, "Nilabh Chatterjee")
    _assign(world, org, project["id"], member)
    _disable(member)

    body = _team(world, project["id"], _super_admin(world, org)).json()
    assert body["members_total"] == 1
    assert body["members_active"] == 0
    assert body["members"][0]["status"] == "disabled"
    assert body["members"][0]["active"] is False


def test_an_empty_team_is_an_empty_list_not_an_error(world: World) -> None:
    org = world.org()
    project = _create(world, org)
    body = _team(world, project["id"], _super_admin(world, org)).json()
    assert body["members"] == []
    assert (body["members_total"], body["members_active"]) == (0, 0)


def test_no_contact_details_are_exposed(world: World) -> None:
    """The screen asks for the person, their role and their status - not their contact."""
    org = world.org()
    project = _create(world, org)
    member = _user_row(org, "Parvathy Iyer")
    _assign(world, org, project["id"], member)

    response = _team(world, project["id"], _super_admin(world, org))
    assert "@example.test" not in response.text
    assert not {"email", "phone"} & set(response.json()["members"][0])


# -- the other projects a member is on ---------------------------------------------------


def test_the_other_projects_of_a_member_are_listed(world: World) -> None:
    org = world.org()
    first = _create(world, org, code="EPC-001")
    second = _create(world, org, code="MFG-002", name="Halol Press Line")
    member = _user_row(org, "Devendra Pawar")
    _assign(world, org, first["id"], member)
    _assign(world, org, second["id"], member, "engineer_in_charge")

    body = _team(world, first["id"], _super_admin(world, org)).json()
    others = body["members"][0]["other_projects"]
    assert [p["code"] for p in others] == ["MFG-002"]
    assert others[0]["name"] == "Halol Press Line"


def test_a_super_admin_sees_every_other_project_of_their_company(world: World) -> None:
    """A Super Admin sees every project of their own company, so nothing is held back."""
    org = world.org()
    first = _create(world, org, code="EPC-001")
    second = _create(world, org, code="MFG-002", name="Halol Press Line")
    third = _create(world, org, code="CIV-003", name="Nagpur Ring Road")
    member = _user_row(org, "Devendra Pawar")
    for project in (first, second, third):
        _assign(world, org, project["id"], member)

    body = _team(world, first["id"], _super_admin(world, org)).json()
    assert [p["code"] for p in body["members"][0]["other_projects"]] == ["CIV-003", "MFG-002"]


def test_a_project_the_reader_may_not_see_is_left_out_with_no_hint(world: World) -> None:
    """Requirement 4, 'subject to access permissions', checked on the read itself.

    The endpoints are Super Admin only and a Super Admin sees every project of the company,
    so the filter is proved one level down, with a reader who is not one.
    """
    org = world.org()
    shared = _create(world, org, code="EPC-001")
    secret = _create(world, org, code="MFG-002", name="Halol Press Line")
    colleague = _user_row(org, "Devendra Pawar")
    reader = _user_row(org, "Only Here")
    for project in (shared, secret):
        _assign(world, org, project["id"], colleague)
    _assign(world, org, shared["id"], reader, "engineer_in_charge")

    acting = Principal(
        user_id=reader,
        org_id=org.id,
        org_kind=org.kind,
        permissions=frozenset({"projects.view"}),
    )
    with tenant_session(org_id=org.id, org_kind=org.kind, user_id=reader) as db:
        body = service.screen(db, acting, uuid.UUID(shared["id"]))
    listed = {m["full_name"]: m["other_projects"] for m in body["members"]}
    assert listed["Devendra Pawar"] == []  # no code, no name, and no count
    assert listed["Only Here"] == []


def test_this_project_is_never_listed_among_the_others(world: World) -> None:
    org = world.org()
    project = _create(world, org)
    member = _user_row(org)
    _assign(world, org, project["id"], member)

    body = _team(world, project["id"], _super_admin(world, org)).json()
    assert body["members"][0]["other_projects"] == []


# -- who may read it ---------------------------------------------------------------------


def test_only_a_super_admin_may_read_the_screen(world: World) -> None:
    """`role-screen-access.md` gives screen 8 to the Super Admin and to nobody else."""
    org = world.org()
    project = _create(world, org)
    assert _team(world, project["id"], world.user(org)).status_code == 403
    for permissions in (
        ("projects.view",),
        ("projects.view_all",),
        ("projects.team.manage", "projects.view_all"),
        ("projects.manage", "projects.view_all", "projects.team.manage"),
    ):
        refused = _team(world, project["id"], world.user(org, *permissions))
        assert refused.status_code == 403, f"{permissions} must not open screen 8"
    assert _team(world, project["id"], _super_admin(world, org)).status_code == 200


def test_the_role_comes_from_the_companys_own_role_list(world: World) -> None:
    """The check is the existing one: the role row, not a permission on the token."""
    org = world.org()
    project = _create(world, org)
    person = _user_row(org, "Later A Super Admin")
    headers = _acting_as(world, org, person)  # no permissions on the token at all
    assert _team(world, project["id"], headers).status_code == 403
    _grant_super_admin(org, person)
    assert _team(world, project["id"], headers).status_code == 200


def test_an_employee_keeps_their_own_project_access(world: World) -> None:
    """Requirement 3: nothing changes for an employee's own projects.

    They cannot open screen 8, and they still read their own project and its team through
    `projects`, where a project they are not on still answers 404.
    """
    org = world.org()
    mine = _create(world, org, code="EPC-001")
    theirs = _create(world, org, code="MFG-002", name="Halol Press Line")
    member = _user_row(org, "Satish Vernekar")
    _assign(world, org, mine["id"], member)
    headers = _acting_as(world, org, member, "projects.view")

    assert _team(world, mine["id"], headers).status_code == 403  # screen 8 is not theirs

    listed = world.client.get(PROJECTS, headers=headers)
    assert [p["code"] for p in listed.json()] == ["EPC-001"]
    assert world.client.get(f"{PROJECTS}/{mine['id']}", headers=headers).status_code == 200
    own_team = world.client.get(f"{PROJECTS}/{mine['id']}/team", headers=headers)
    assert own_team.status_code == 200
    assert [m["project_role"] for m in own_team.json()] == ["project_manager"]
    assert world.client.get(f"{PROJECTS}/{theirs['id']}", headers=headers).status_code == 404
    assert world.client.get(f"{PROJECTS}/{theirs['id']}/team", headers=headers).status_code == 404


def test_a_vendor_cannot_read_a_project_team(world: World) -> None:
    """A supplier has no business on a buyer's project team, whatever permissions say."""
    buyer = world.org()
    project = _create(world, buyer)
    vendor = world.org(kind=OrgKind.VENDOR)
    response = _team(world, project["id"], world.user(vendor, "projects.view_all"))
    assert response.status_code == 403


def test_signing_in_is_required(world: World) -> None:
    org = world.org()
    project = _create(world, org)
    assert world.client.get(f"{TEAMS}/{project['id']}").status_code == 401


def test_one_company_never_sees_another_companys_team(world: World) -> None:
    """Not even the other company's Super Admin: 404, never 403, so nothing is confirmed."""
    a, b = world.org(), world.org()
    project = _create(world, a)
    member = _user_row(a, "Rukmini Deshpande")
    _assign(world, a, project["id"], member)

    response = _team(world, project["id"], _super_admin(world, b))
    assert response.status_code == 404
    assert "Rukmini Deshpande" not in response.text


def test_an_unknown_project_is_not_found(world: World) -> None:
    org = world.org()
    assert _team(world, str(uuid.uuid4()), _super_admin(world, org)).status_code == 404


# -- the roles a person may be given -----------------------------------------------------


def test_the_assignable_roles_are_the_ones_assignment_accepts(world: World) -> None:
    org = world.org()
    project = _create(world, org)
    offered = world.client.get(f"{TEAMS}/roles", headers=_super_admin(world, org))
    assert offered.status_code == 200, offered.text
    roles = offered.json()["roles"]
    assert "project_manager" in roles and "engineer_in_charge" in roles
    assert roles == sorted(roles)

    # Every offered role is really accepted by the existing assignment endpoint.
    member = _user_row(org)
    for role in roles:
        _assign(world, org, project["id"], member, role)


def test_the_role_list_is_super_admin_only(world: World) -> None:
    org = world.org()
    assert world.client.get(f"{TEAMS}/roles", headers=world.user(org)).status_code == 403
    refused = world.client.get(f"{TEAMS}/roles", headers=world.user(org, "projects.view_all"))
    assert refused.status_code == 403
    assert world.client.get(f"{TEAMS}/roles").status_code == 401


# -- the assignment and removal this screen relies on ------------------------------------


def test_assigning_and_removing_go_through_the_existing_endpoints(world: World) -> None:
    """Requirements 5 and 6: already built in `projects`, so only used and checked here."""
    org = world.org()
    project = _create(world, org)
    member = _user_row(org, "Satish Vernekar")
    _assign(world, org, project["id"], member, "project_manager")
    _assign(world, org, project["id"], member, "engineer_in_charge")
    admin = world.user(org, "projects.team.manage", "projects.view_all")
    reader = _super_admin(world, org)

    dropped = world.client.delete(
        f"{PROJECTS}/{project['id']}/team/{member}/engineer_in_charge", headers=admin
    )
    assert dropped.status_code == 204
    body = _team(world, project["id"], reader).json()
    assert [r["project_role"] for r in body["members"][0]["roles"]] == ["project_manager"]

    world.client.delete(f"{PROJECTS}/{project['id']}/team/{member}/project_manager", headers=admin)
    assert _team(world, project["id"], reader).json()["members"] == []


def test_the_screen_adds_no_write_endpoints_of_its_own(world: World) -> None:
    """Nothing is written through /project-teams: the existing endpoints own that."""
    org = world.org()
    project = _create(world, org)
    member = _user_row(org)
    admin = _super_admin(world, org)
    for response in (
        world.client.post(
            f"{TEAMS}/{project['id']}",
            json={"user_id": str(member), "project_role": "project_manager"},
            headers=admin,
        ),
        world.client.delete(f"{TEAMS}/{project['id']}/{member}", headers=admin),
    ):
        assert response.status_code in (404, 405)  # no such endpoint here


# -- the project's sites and stores (read only, from Aarya's inventory module) ------------


def _panel(acx: Acx, b: Buyer, project_id: str) -> dict[str, Any]:
    response = acx.client.get(f"{TEAMS}/{project_id}", headers=b.admin)
    assert response.status_code == 200, response.text
    return dict(response.json())


def _add_store(acx: Acx, b: Buyer, project_id: str, name: str, **over: Any) -> dict[str, Any]:
    body = {"project_id": project_id, "name": name, "kind": "Site store", **over}
    created = acx.client.post(f"{API}/inventory/stores", json=body, headers=b.admin)
    assert created.status_code == 201, created.text
    return dict(created.json())


def test_a_projects_stores_are_listed_beside_its_team(acx: Acx) -> None:
    """Requirement: screen 8 shows the project's sites and stores (JM p.17-18).

    They are read through `inventory.public.stores_of`; nothing is created or copied here.
    """
    b = acx.buyer()
    licence(b, "inventory.core", "materials.catalogue")
    project_id = make_project(acx, b)
    manager_id, _ = acx.member(b, "store_manager")
    _add_store(acx, b, project_id, "Yard", kind="Yard / laydown")
    _add_store(acx, b, project_id, "Main store", manager_user_id=str(manager_id))
    closed = _add_store(acx, b, project_id, "Old shed")
    shut = acx.client.patch(
        f"{API}/inventory/stores/{closed['id']}", json={"active": False}, headers=b.admin
    )
    assert shut.status_code == 200, shut.text

    body = _panel(acx, b, project_id)
    assert body["stores_available"] is True
    assert [(s["name"], s["kind"], s["active"]) for s in body["stores"]] == [
        ("Main store", "Site store", True),
        ("Old shed", "Site store", False),
        ("Yard", "Yard / laydown", True),
    ]
    assert (body["stores_total"], body["stores_active"]) == (3, 2)
    assert body["project"]["id"] == project_id
    assert "members" in body  # the team is still there


def test_a_project_with_no_store_yet_is_available_and_empty(acx: Acx) -> None:
    """Licensed but nothing added yet: that is an empty list, not "not available"."""
    b = acx.buyer()
    licence(b, "inventory.core", "materials.catalogue")
    body = _panel(acx, b, make_project(acx, b))
    assert (body["stores_available"], body["stores"]) == (True, [])
    assert (body["stores_total"], body["stores_active"]) == (0, 0)


def test_a_company_without_the_inventory_licence_still_gets_its_team(acx: Acx) -> None:
    """Requirement: a company that is not licensed for Inventory is handled safely.

    The panel answers, says the stores cannot be read, and never pretends the project has
    none. Nothing about the Inventory module is disclosed either way.
    """
    b = acx.buyer()
    project_id = make_project(acx, b)
    assert acx.client.post(
        f"{API}/projects/{project_id}/team",
        json={"user_id": str(acx.member(b)[0]), "project_role": "project_manager"},
        headers=b.admin,
    ).status_code in (200, 201, 204)

    body = _panel(acx, b, project_id)
    assert body["stores_available"] is False
    assert (body["stores"], body["stores_total"], body["stores_active"]) == ([], 0, 0)
    assert body["members_total"] == 1  # the team read is untouched
    assert acx.client.get(f"{API}/inventory/stores", headers=b.admin).status_code == 404


def test_switching_the_inventory_module_off_hides_the_stores(world: World, acx: Acx) -> None:
    """A licensed company that has switched Inventory off is the same safe case."""
    b = acx.buyer()
    licence(b, "inventory.core", "materials.catalogue")
    project_id = make_project(acx, b)
    _add_store(acx, b, project_id, "Main store")
    assert _panel(acx, b, project_id)["stores_available"] is True

    world.switch_off(Org(b.org_id, OrgKind.BUYER), "inventory.core")
    body = _panel(acx, b, project_id)
    assert (body["stores_available"], body["stores"]) == (False, [])


def test_without_the_inventory_module_the_panel_still_answers(world: World) -> None:
    """A deployment without Inventory at all: no directory is registered, no error."""
    org = world.org()
    project_row = _create(world, org)
    member = _user_row(org, "Satish Vernekar")
    _assign(world, org, project_row["id"], member)
    unregister_store_directory()
    try:
        assert store_directory_available() is False
        body = _team(world, project_row["id"], _super_admin(world, org)).json()
    finally:
        wire_project_stores(world.client.app.state.registry)  # type: ignore[union-attr]
    assert (body["stores_available"], body["stores"]) == (False, [])
    assert [m["full_name"] for m in body["members"]] == ["Satish Vernekar"]
    assert store_directory_available() is True


def test_one_company_never_sees_another_companys_stores(acx: Acx) -> None:
    """Company isolation, kept by the caller's own row-level security."""
    first, second = acx.buyer(), acx.buyer()
    for b in (first, second):
        licence(b, "inventory.core", "materials.catalogue")
    theirs = make_project(acx, first)
    _add_store(acx, first, theirs, "Dahej yard")
    mine = make_project(acx, second)
    _add_store(acx, second, mine, "Halol store")

    assert [s["name"] for s in _panel(acx, second, mine)["stores"]] == ["Halol store"]
    refused = acx.client.get(f"{TEAMS}/{theirs}", headers=second.admin)
    assert refused.status_code == 404, "another company's project is 404, never 403"
    assert "Dahej yard" not in refused.text


def test_the_stores_are_read_only_here(acx: Acx) -> None:
    """Adding and changing a store stays in `inventory`; this screen only reads."""
    b = acx.buyer()
    licence(b, "inventory.core", "materials.catalogue")
    project_id = make_project(acx, b)
    for response in (
        acx.client.post(
            f"{TEAMS}/{project_id}/stores",
            json={"name": "Sneaky store", "kind": "Site store"},
            headers=b.admin,
        ),
        acx.client.delete(f"{TEAMS}/{project_id}/stores/{uuid.uuid4()}", headers=b.admin),
    ):
        assert response.status_code in (404, 405)  # no such endpoint here
    assert _panel(acx, b, project_id)["stores"] == []
