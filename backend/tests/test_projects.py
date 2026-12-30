"""Projects, their departments and their teams.

The rules under test are the founder's: a person sees only the projects they are assigned
to (JM p.17-18), department CAPEX shares must total 100% (JM p.16), and assigning someone
to a project is what lets the approval engine treat them as that project's manager or
engineer-in-charge.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text

from app.core.db import owner_engine, tenant_session
from app.core.principal import Principal
from app.platform.access.public import in_scope
from app.platform.projects import public as projects
from tests.conftest import Org, World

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


def _user_row(org: Org, name: str = "Member") -> uuid.UUID:
    """A real user row, because a project member must be an active user of the company."""
    user_id = uuid.uuid4()
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, org_id, full_name, email, status)"
                " VALUES (:id, :org, :n, :e, 'active')"
            ),
            {"id": user_id, "org": org.id, "n": name, "e": f"{user_id}@example.test"},
        )
    return user_id


def _acting_as(world: World, org: Org, user_id: uuid.UUID, *permissions: str) -> dict[str, str]:
    """Headers for a named user, where `world.user` would invent one."""
    token = uuid.uuid4().hex
    world.auth.tokens[token] = Principal(
        user_id=user_id,
        org_id=org.id,
        org_kind=org.kind,
        permissions=frozenset(permissions),
    )
    return {"Authorization": f"Bearer {token}"}


def _principal(org: Org, user_id: uuid.UUID) -> Principal:
    return Principal(user_id=user_id, org_id=org.id, org_kind=org.kind, permissions=frozenset())


def _create(world: World, org: Org, **over: Any) -> dict[str, Any]:
    headers = world.user(org, "projects.manage", "projects.view_all")
    response = world.client.post("/api/v1/projects", json={**PROJECT, **over}, headers=headers)
    assert response.status_code == 201, response.text
    return dict(response.json())


def test_create_and_read_a_project(world: World) -> None:
    org = world.org()
    created = _create(world, org)
    assert created["code"] == "EPC-001"
    assert created["status"] == "draft"
    assert created["contract_value_paise"] == 100_000_000_000

    headers = world.user(org, "projects.view_all")
    read = world.client.get(f"/api/v1/projects/{created['id']}", headers=headers)
    assert read.status_code == 200
    assert read.json()["name"] == PROJECT["name"]
    assert read.json()["capex_share_total_bp"] == 0


def test_project_code_is_unique_per_company_not_globally(world: World) -> None:
    a, b = world.org(), world.org()
    _create(world, a)
    _create(world, b)  # the same code in another company is fine

    headers = world.user(a, "projects.manage")
    again = world.client.post("/api/v1/projects", json=PROJECT, headers=headers)
    assert again.status_code == 409


def test_a_person_sees_only_the_projects_they_are_on(world: World) -> None:
    org = world.org()
    mine = _create(world, org, code="EPC-001")
    theirs = _create(world, org, code="MFG-002", name="Halol Press Line")

    member = _user_row(org)
    admin = world.user(org, "projects.team.manage", "projects.view_all")
    assert (
        world.client.post(
            f"/api/v1/projects/{mine['id']}/team",
            json={"user_id": str(member), "project_role": "project_manager"},
            headers=admin,
        ).status_code
        == 204
    )

    headers = _acting_as(world, org, member, "projects.view")
    listed = world.client.get("/api/v1/projects", headers=headers)
    assert [p["code"] for p in listed.json()] == ["EPC-001"]

    hidden = world.client.get(f"/api/v1/projects/{theirs['id']}", headers=headers)
    assert hidden.status_code == 404, "a project you are not on must not even confirm it exists"


def test_view_all_sees_every_project(world: World) -> None:
    org = world.org()
    _create(world, org, code="EPC-001")
    _create(world, org, code="MFG-002", name="Halol Press Line")

    headers = world.user(org, "projects.view_all")
    listed = world.client.get("/api/v1/projects", headers=headers)
    assert sorted(p["code"] for p in listed.json()) == ["EPC-001", "MFG-002"]


def test_projects_of_one_company_are_invisible_to_another(world: World) -> None:
    a, b = world.org(), world.org()
    theirs = _create(world, a)

    headers = world.user(b, "projects.view_all")
    assert world.client.get("/api/v1/projects", headers=headers).json() == []
    assert world.client.get(f"/api/v1/projects/{theirs['id']}", headers=headers).status_code == 404


def test_department_shares_must_total_one_hundred_percent(world: World) -> None:
    org = world.org()
    project = _create(world, org)
    headers = world.user(org, "projects.manage", "projects.view_all")

    short = world.client.put(
        f"/api/v1/projects/{project['id']}/departments",
        json={"departments": [{"name": "Civil", "capex_share_bp": 6000}]},
        headers=headers,
    )
    assert short.status_code == 409
    assert "100%" in short.json()["detail"]

    ok = world.client.put(
        f"/api/v1/projects/{project['id']}/departments",
        json={
            "departments": [
                {"name": "Civil", "capex_share_bp": 6000},
                {"name": "Mechanical", "capex_share_bp": 2500},
                {"name": "Electrical", "capex_share_bp": 1500},
            ]
        },
        headers=headers,
    )
    assert ok.status_code == 200
    assert sum(d["capex_share_bp"] for d in ok.json()) == 10000


def test_a_failed_department_write_changes_nothing(world: World) -> None:
    org = world.org()
    project = _create(world, org)
    headers = world.user(org, "projects.manage", "projects.view_all")
    world.client.put(
        f"/api/v1/projects/{project['id']}/departments",
        json={"departments": [{"name": "Civil", "capex_share_bp": 10000}]},
        headers=headers,
    )

    world.client.put(
        f"/api/v1/projects/{project['id']}/departments",
        json={"departments": [{"name": "Civil", "capex_share_bp": 4000}]},
        headers=headers,
    )

    still = world.client.get(f"/api/v1/projects/{project['id']}/departments", headers=headers)
    assert [(d["name"], d["capex_share_bp"]) for d in still.json()] == [("Civil", 10000)]


def test_a_project_goes_live_only_when_its_shares_total_one_hundred(world: World) -> None:
    org = world.org()
    project = _create(world, org)
    headers = world.user(org, "projects.manage", "projects.view_all")

    too_soon = world.client.post(
        f"/api/v1/projects/{project['id']}/status", json={"status": "active"}, headers=headers
    )
    assert too_soon.status_code == 409

    world.client.put(
        f"/api/v1/projects/{project['id']}/departments",
        json={"departments": [{"name": "Civil", "capex_share_bp": 10000}]},
        headers=headers,
    )
    live = world.client.post(
        f"/api/v1/projects/{project['id']}/status", json={"status": "active"}, headers=headers
    )
    assert live.status_code == 200 and live.json()["status"] == "active"


def test_assigning_a_member_grants_the_project_scope_the_approvals_read(world: World) -> None:
    """The point of the module: one assignment, one truth. The approval engine decides
    whether a Project Manager may act from access scopes, so the two must not drift."""
    org = world.org()
    project = _create(world, org)
    member = _user_row(org)
    admin = world.user(org, "projects.team.manage", "projects.view_all")

    world.client.post(
        f"/api/v1/projects/{project['id']}/team",
        json={"user_id": str(member), "project_role": "project_manager"},
        headers=admin,
    )

    acting = _principal(org, member)
    with tenant_session(org_id=org.id, org_kind=org.kind, user_id=member) as db:
        assert in_scope(db, acting, "project", uuid.UUID(project["id"])) is True
        assert projects.is_member(db, member, uuid.UUID(project["id"])) is True


def test_removing_one_of_two_roles_keeps_the_person_on_the_project(world: World) -> None:
    org = world.org()
    project = _create(world, org)
    member = _user_row(org)
    admin = world.user(org, "projects.team.manage", "projects.view_all")
    for role in ("project_manager", "engineer_in_charge"):
        world.client.post(
            f"/api/v1/projects/{project['id']}/team",
            json={"user_id": str(member), "project_role": role},
            headers=admin,
        )

    dropped = world.client.delete(
        f"/api/v1/projects/{project['id']}/team/{member}/engineer_in_charge", headers=admin
    )
    assert dropped.status_code == 204

    acting = _principal(org, member)
    with tenant_session(org_id=org.id, org_kind=org.kind, user_id=member) as db:
        assert projects.is_member(db, member, uuid.UUID(project["id"])) is True
        assert in_scope(db, acting, "project", uuid.UUID(project["id"])) is True

    world.client.delete(
        f"/api/v1/projects/{project['id']}/team/{member}/project_manager", headers=admin
    )
    with tenant_session(org_id=org.id, org_kind=org.kind, user_id=member) as db:
        assert projects.is_member(db, member, uuid.UUID(project["id"])) is False
        assert in_scope(db, acting, "project", uuid.UUID(project["id"])) is False


def test_someone_from_another_company_cannot_join(world: World) -> None:
    """404, not 409: a user of another company does not exist for this one, so its user
    ids cannot be probed. The global `user_active` check would have said yes."""
    org, other = world.org(), world.org()
    project = _create(world, org)
    stranger = _user_row(other)
    admin = world.user(org, "projects.team.manage", "projects.view_all")

    refused = world.client.post(
        f"/api/v1/projects/{project['id']}/team",
        json={"user_id": str(stranger), "project_role": "project_manager"},
        headers=admin,
    )
    assert refused.status_code == 404
    with tenant_session(org_id=org.id, org_kind=org.kind) as db:
        assert projects.team(db, uuid.UUID(project["id"])) == []


def test_a_disabled_colleague_cannot_join(world: World) -> None:
    org = world.org()
    project = _create(world, org)
    member = _user_row(org)
    with owner_engine().begin() as conn:
        conn.execute(text("UPDATE users SET status = 'disabled' WHERE id = :u"), {"u": member})
    admin = world.user(org, "projects.team.manage", "projects.view_all")

    refused = world.client.post(
        f"/api/v1/projects/{project['id']}/team",
        json={"user_id": str(member), "project_role": "project_manager"},
        headers=admin,
    )
    assert refused.status_code == 409


def test_a_department_head_must_be_a_colleague(world: World) -> None:
    org, other = world.org(), world.org()
    project = _create(world, org)
    stranger = _user_row(other)
    headers = world.user(org, "projects.manage", "projects.view_all")

    refused = world.client.put(
        f"/api/v1/projects/{project['id']}/departments",
        json={
            "departments": [
                {"name": "Civil", "head_user_id": str(stranger), "capex_share_bp": 10000}
            ]
        },
        headers=headers,
    )
    assert refused.status_code == 404


def test_an_unknown_role_is_refused(world: World) -> None:
    org = world.org()
    project = _create(world, org)
    member = _user_row(org)
    admin = world.user(org, "projects.team.manage", "projects.view_all")

    refused = world.client.post(
        f"/api/v1/projects/{project['id']}/team",
        json={"user_id": str(member), "project_role": "chief_of_vibes"},
        headers=admin,
    )
    assert refused.status_code == 409


def test_permissions_are_deny_by_default(world: World) -> None:
    org = world.org()
    project = _create(world, org)
    nobody = world.user(org)
    viewer = world.user(org, "projects.view_all")

    assert world.client.get("/api/v1/projects", headers=nobody).status_code == 403
    assert world.client.post("/api/v1/projects", json=PROJECT, headers=viewer).status_code == 403, (
        "viewing is not managing"
    )
    member = _user_row(org)
    assert (
        world.client.post(
            f"/api/v1/projects/{project['id']}/team",
            json={"user_id": str(member), "project_role": "project_manager"},
            headers=viewer,
        ).status_code
        == 403
    ), "managing a project is not managing its team"


def test_a_closed_project_cannot_be_edited(world: World) -> None:
    org = world.org()
    project = _create(world, org)
    headers = world.user(org, "projects.manage", "projects.view_all")
    world.client.post(
        f"/api/v1/projects/{project['id']}/status", json={"status": "closed"}, headers=headers
    )

    refused = world.client.patch(
        f"/api/v1/projects/{project['id']}", json={"name": "New name"}, headers=headers
    )
    assert refused.status_code == 409


@pytest.mark.parametrize("field", ["code", "business_model"])
def test_code_and_business_model_cannot_be_edited(world: World, field: str) -> None:
    org = world.org()
    project = _create(world, org)
    headers = world.user(org, "projects.manage", "projects.view_all")

    refused = world.client.patch(
        f"/api/v1/projects/{project['id']}", json={field: "other"}, headers=headers
    )
    assert refused.status_code == 422


def test_a_person_without_projects_view_can_still_name_their_own_projects(world: World) -> None:
    """The requisition form needs the project's name; an engineer has no `projects.view`."""
    org = world.org()
    mine = _create(world, org)
    _create(world, org, code="EPC-002", name="Somebody else's project")
    admin = world.user(org, "projects.manage", "projects.view_all", "projects.team.manage")
    url = f"/api/v1/projects/{mine['id']}"
    departments = [{"name": "Civil", "capex_share_bp": 10_000}]
    r = world.client.put(f"{url}/departments", json={"departments": departments}, headers=admin)
    assert r.status_code == 200, r.text
    engineer_id = _user_row(org)
    r = world.client.post(
        f"{url}/team",
        json={"user_id": str(engineer_id), "project_role": "engineer_in_charge"},
        headers=admin,
    )
    assert r.status_code < 300, r.text

    engineer = _acting_as(world, org, engineer_id)
    assert world.client.get("/api/v1/projects", headers=engineer).status_code == 403
    [seen] = world.client.get("/api/v1/projects/mine", headers=engineer).json()
    assert (seen["code"], seen["name"]) == ("EPC-001", PROJECT["name"])
    assert [d["name"] for d in seen["departments"]] == ["Civil"]
    assert "contract_value_paise" not in str(seen) and "capex_share_bp" not in str(seen)
    stranger = _acting_as(world, org, _user_row(org))
    assert world.client.get("/api/v1/projects/mine", headers=stranger).json() == []
