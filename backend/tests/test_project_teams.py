"""The Project Teams screen (screen 8), read side.

The team itself belongs to Ayush's `projects` module; this screen reads it and adds what
the prototype shows next to each person: their name, whether their account is active, every
role they hold on this project, and which other projects they are on. The tests below also
cover the assignment and removal that already exist, because the screen depends on them.

The two rules that matter most here are the founder's: a person sees only the projects they
are assigned to (JM p.17-18), and one company never sees another's people.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text

from app.core.db import owner_engine
from app.core.principal import OrgKind, Principal
from tests.conftest import Org, World

TEAMS = "/api/v1/project-teams"
PROJECTS = "/api/v1/projects"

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

    body = _team(world, project["id"], world.user(org, "projects.view_all")).json()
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

    body = _team(world, project["id"], world.user(org, "projects.view_all")).json()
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

    body = _team(world, project["id"], world.user(org, "projects.view_all")).json()
    assert body["members_total"] == 1
    assert body["members_active"] == 0
    assert body["members"][0]["status"] == "disabled"
    assert body["members"][0]["active"] is False


def test_an_empty_team_is_an_empty_list_not_an_error(world: World) -> None:
    org = world.org()
    project = _create(world, org)
    body = _team(world, project["id"], world.user(org, "projects.view_all")).json()
    assert body["members"] == []
    assert (body["members_total"], body["members_active"]) == (0, 0)


def test_no_contact_details_are_exposed(world: World) -> None:
    """The screen asks for the person, their role and their status - not their contact."""
    org = world.org()
    project = _create(world, org)
    member = _user_row(org, "Parvathy Iyer")
    _assign(world, org, project["id"], member)

    response = _team(world, project["id"], world.user(org, "projects.view_all"))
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

    body = _team(world, first["id"], world.user(org, "projects.view_all")).json()
    others = body["members"][0]["other_projects"]
    assert [p["code"] for p in others] == ["MFG-002"]
    assert others[0]["name"] == "Halol Press Line"


def test_a_project_the_viewer_may_not_see_is_left_out_with_no_hint(world: World) -> None:
    """Requirement 4 is 'subject to access permissions': no code, no name, and no count."""
    org = world.org()
    shared = _create(world, org, code="EPC-001")
    secret = _create(world, org, code="MFG-002", name="Halol Press Line")
    colleague = _user_row(org, "Devendra Pawar")
    viewer = _user_row(org, "Only Here")
    for project in (shared, secret):
        _assign(world, org, project["id"], colleague)
    _assign(world, org, shared["id"], viewer, "engineer_in_charge")

    headers = _acting_as(world, org, viewer, "projects.view")
    response = _team(world, shared["id"], headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert "Halol Press Line" not in response.text
    assert str(secret["id"]) not in response.text
    listed = {m["full_name"]: m["other_projects"] for m in body["members"]}
    assert listed["Devendra Pawar"] == []


def test_this_project_is_never_listed_among_the_others(world: World) -> None:
    org = world.org()
    project = _create(world, org)
    member = _user_row(org)
    _assign(world, org, project["id"], member)

    body = _team(world, project["id"], world.user(org, "projects.view_all")).json()
    assert body["members"][0]["other_projects"] == []


# -- who may read it ---------------------------------------------------------------------


def test_a_person_reaches_only_the_teams_of_their_own_projects(world: World) -> None:
    org = world.org()
    mine = _create(world, org, code="EPC-001")
    theirs = _create(world, org, code="MFG-002", name="Halol Press Line")
    member = _user_row(org)
    _assign(world, org, mine["id"], member)

    headers = _acting_as(world, org, member, "projects.view")
    assert _team(world, mine["id"], headers).status_code == 200
    hidden = _team(world, theirs["id"], headers)
    assert hidden.status_code == 404, "a project you are not on must not confirm it exists"


def test_reading_a_team_needs_a_project_read_permission(world: World) -> None:
    org = world.org()
    project = _create(world, org)
    assert _team(world, project["id"], world.user(org)).status_code == 403
    assert _team(world, project["id"], world.user(org, "projects.team.manage")).status_code == 403
    assert _team(world, project["id"], world.user(org, "projects.view_all")).status_code == 200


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
    a, b = world.org(), world.org()
    project = _create(world, a)
    member = _user_row(a, "Rukmini Deshpande")
    _assign(world, a, project["id"], member)

    response = _team(world, project["id"], world.user(b, "projects.view_all"))
    assert response.status_code == 404
    assert "Rukmini Deshpande" not in response.text


def test_an_unknown_project_is_not_found(world: World) -> None:
    org = world.org()
    assert _team(world, str(uuid.uuid4()), world.user(org, "projects.view_all")).status_code == 404


# -- the roles a person may be given -----------------------------------------------------


def test_the_assignable_roles_are_the_ones_assignment_accepts(world: World) -> None:
    org = world.org()
    project = _create(world, org)
    offered = world.client.get(f"{TEAMS}/roles", headers=world.user(org, "projects.view_all"))
    assert offered.status_code == 200, offered.text
    roles = offered.json()["roles"]
    assert "project_manager" in roles and "engineer_in_charge" in roles
    assert roles == sorted(roles)

    # Every offered role is really accepted by the existing assignment endpoint.
    member = _user_row(org)
    for role in roles:
        _assign(world, org, project["id"], member, role)


def test_the_role_list_needs_a_project_read_permission(world: World) -> None:
    org = world.org()
    assert world.client.get(f"{TEAMS}/roles", headers=world.user(org)).status_code == 403


# -- the assignment and removal this screen relies on ------------------------------------


def test_assigning_and_removing_go_through_the_existing_endpoints(world: World) -> None:
    """Requirements 5 and 6: already built in `projects`, so only used and checked here."""
    org = world.org()
    project = _create(world, org)
    member = _user_row(org, "Satish Vernekar")
    _assign(world, org, project["id"], member, "project_manager")
    _assign(world, org, project["id"], member, "engineer_in_charge")
    admin = world.user(org, "projects.team.manage", "projects.view_all")

    dropped = world.client.delete(
        f"{PROJECTS}/{project['id']}/team/{member}/engineer_in_charge", headers=admin
    )
    assert dropped.status_code == 204
    body = _team(world, project["id"], admin).json()
    assert [r["project_role"] for r in body["members"][0]["roles"]] == ["project_manager"]

    world.client.delete(f"{PROJECTS}/{project['id']}/team/{member}/project_manager", headers=admin)
    assert _team(world, project["id"], admin).json()["members"] == []


def test_the_screen_adds_no_write_endpoints_of_its_own(world: World) -> None:
    """Nothing is written through /project-teams: the existing endpoints own that."""
    org = world.org()
    project = _create(world, org)
    member = _user_row(org)
    admin = world.user(org, "projects.team.manage", "projects.view_all")
    for response in (
        world.client.post(
            f"{TEAMS}/{project['id']}",
            json={"user_id": str(member), "project_role": "project_manager"},
            headers=admin,
        ),
        world.client.delete(f"{TEAMS}/{project['id']}/{member}", headers=admin),
    ):
        assert response.status_code in (404, 405)  # no such endpoint here
