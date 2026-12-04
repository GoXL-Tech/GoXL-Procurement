"""Material Master, Phase 2: the catalogue endpoints and a material on a project.

Covered here: adding, viewing, editing, searching, filtering and switching off materials;
managing categories; assigning a material to a project with its rates and approved
quantity; the licence check; the two permissions; company isolation; project access; the
history log; and what happens while the projects module is not available.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import owner_engine
from app.core.principal import OrgKind
from app.core.registry_state import get_registry
from app.main import wire_project_directory
from app.modules.materials import public, service
from tests.access_harness import Acx, Buyer
from tests.conftest import Org

API = "/api/v1/materials"
CAPABILITY = "materials.catalogue"


def entitle(acx: Acx, buyer: Buyer) -> None:
    """Give the company the licence this module needs."""
    acx.world.entitle(Org(buyer.org_id, OrgKind.BUYER), CAPABILITY)


@pytest.fixture
def buyer(acx: Acx) -> Buyer:
    """A licensed company whose Super Admin may view and manage (ADR-0016, rule 5)."""
    b = acx.buyer()
    entitle(acx, b)
    return b


@pytest.fixture
def projects_available() -> Iterator[list[uuid.UUID]]:
    """Stands in for the projects module: the ids it would confirm."""
    known: list[uuid.UUID] = []

    def check(db: Session, org_id: uuid.UUID, project_id: uuid.UUID) -> bool:
        return project_id in known

    public.register_project_directory(check)
    yield known
    # Put back whatever the application wires, instead of leaving the port empty for
    # every later test in the session: the projects module now answers it for real.
    wire_project_directory(get_registry())


def get(acx: Acx, b: Buyer, path: str, **params: Any) -> Any:
    return acx.client.get(f"{API}{path}", headers=b.admin, params=params)


def post(acx: Acx, b: Buyer, path: str, body: dict[str, Any] | None = None) -> Any:
    return acx.client.post(f"{API}{path}", json=body or {}, headers=b.admin)


def category(acx: Acx, b: Buyer, code: str = "STL", name: str = "Steel") -> dict[str, Any]:
    r = post(acx, b, "/categories", {"code": code, "name": name})
    assert r.status_code == 201, r.text
    return dict(r.json())


def item(acx: Acx, b: Buyer, code: str = "STL-001", **extra: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "item_code": code,
        "description": extra.pop("description", "TMT bar 12 mm"),
        "uom": extra.pop("uom", "MT"),
    }
    body.update(extra)
    r = post(acx, b, "/items", body)
    assert r.status_code == 201, r.text
    return dict(r.json())


# -- licence and permissions -------------------------------------------------------------


def test_a_company_without_the_licence_sees_nothing(acx: Acx) -> None:
    """An unlicensed module answers 404, so its existence is not disclosed."""
    b = acx.buyer()  # not entitled
    assert get(acx, b, "/items").status_code == 404
    assert get(acx, b, "/categories").status_code == 404
    assert (
        post(acx, b, "/items", {"item_code": "X", "description": "d", "uom": "Nos"}).status_code
        == 404
    )


def test_the_super_admin_holds_both_permissions(acx: Acx, buyer: Buyer) -> None:
    held = acx.perms(buyer, buyer.admin_id)
    assert "materials.view" in held and "materials.manage" in held


def test_a_member_without_permission_is_refused(acx: Acx, buyer: Buyer) -> None:
    member_id, member = acx.member(buyer)
    assert "materials.view" not in acx.perms(buyer, member_id)
    assert acx.client.get(f"{API}/items", headers=member).status_code == 403
    assert (
        acx.client.post(
            f"{API}/items",
            json={"item_code": "A-1", "description": "d", "uom": "Nos"},
            headers=member,
        ).status_code
        == 403
    )


def test_signing_in_is_required(acx: Acx) -> None:
    with TestClient(acx.client.app) as anonymous:
        assert anonymous.get(f"{API}/items").status_code == 401


def test_a_vendor_user_cannot_reach_the_catalogue(acx: Acx) -> None:
    org = acx.world.org(OrgKind.VENDOR)
    _, email = acx.user(org.id, kind=OrgKind.VENDOR)
    headers = acx.login(email)
    assert acx.client.get(f"{API}/items", headers=headers).status_code == 404


# -- categories --------------------------------------------------------------------------


def test_categories_are_added_listed_and_renamed(acx: Acx, buyer: Buyer) -> None:
    created = category(acx, buyer, "CEM", "Cement")
    assert created["code"] == "CEM" and created["name"] == "Cement"
    assert created["source"] == "organisation"

    listed = get(acx, buyer, "/categories").json()
    assert [c["code"] for c in listed] == ["CEM"]

    renamed = acx.client.patch(
        f"{API}/categories/{created['id']}",
        json={"name": "Cement and binders"},
        headers=buyer.admin,
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Cement and binders"
    assert renamed.json()["code"] == "CEM"  # the code never changes


def test_a_category_code_is_used_once(acx: Acx, buyer: Buyer) -> None:
    category(acx, buyer, "STL")
    again = post(acx, buyer, "/categories", {"code": "STL", "name": "Steel again"})
    assert again.status_code == 422 and "already used" in again.text


def test_a_blank_category_is_refused(acx: Acx, buyer: Buyer) -> None:
    assert post(acx, buyer, "/categories", {"code": "   ", "name": "x"}).status_code == 422
    assert post(acx, buyer, "/categories", {"code": "X", "name": " "}).status_code == 422


# -- the catalogue -----------------------------------------------------------------------


def test_a_material_is_added_and_read_back(acx: Acx, buyer: Buyer) -> None:
    cat = category(acx, buyer)
    created = item(
        acx,
        buyer,
        "STL-001",
        specification="Fe 500 D, IS 1786",
        category_id=cat["id"],
        hsn_code="7308",
        approved_brands=["Tata", "JSW"],
    )
    assert created["item_code"] == "STL-001"
    assert created["specification"] == "Fe 500 D, IS 1786"
    assert created["category_id"] == cat["id"]
    assert created["hsn_code"] == "7308"
    assert created["approved_brands"] == ["Tata", "JSW"]
    assert created["status"] == "active"
    assert created["created_by"] == str(buyer.admin_id)

    read = get(acx, buyer, f"/items/{created['id']}")
    assert read.status_code == 200 and read.json() == created


def test_an_item_code_is_used_once_per_company(acx: Acx, buyer: Buyer) -> None:
    item(acx, buyer, "CEM-001")
    again = post(
        acx, buyer, "/items", {"item_code": "CEM-001", "description": "Other", "uom": "Bag"}
    )
    assert again.status_code == 422 and "already used" in again.text


def test_an_item_code_is_never_generated(acx: Acx, buyer: Buyer) -> None:
    """BRG-M1: the scheme is undecided, so the caller must supply the code."""
    r = post(acx, buyer, "/items", {"description": "No code", "uom": "Nos"})
    assert r.status_code == 422


def test_bad_material_values_are_refused(acx: Acx, buyer: Buyer) -> None:
    def add(**body: Any) -> int:
        return post(acx, buyer, "/items", body).status_code

    assert add(item_code="A-1", description="  ", uom="Nos") == 422
    assert add(item_code="A-1", description="d", uom=" ") == 422
    assert add(item_code="A-1", description="d", uom="Nos", hsn_code="73O8") == 422
    assert add(item_code="A-1", description="d", uom="Nos", category_id=str(uuid.uuid4())) == 404
    assert add(item_code="A-1", description="d", uom="Nos", unknown_field=1) == 422


def test_a_material_is_edited_but_its_code_stays(acx: Acx, buyer: Buyer) -> None:
    created = item(acx, buyer, "STL-002")
    r = acx.client.patch(
        f"{API}/items/{created['id']}",
        json={"description": "TMT bar 16 mm", "approved_brands": ["SAIL"]},
        headers=buyer.admin,
    )
    assert r.status_code == 200, r.text
    assert r.json()["description"] == "TMT bar 16 mm"
    assert r.json()["approved_brands"] == ["SAIL"]
    assert r.json()["item_code"] == "STL-002"
    assert r.json()["updated_by"] == str(buyer.admin_id)

    refused = acx.client.patch(
        f"{API}/items/{created['id']}", json={"item_code": "STL-999"}, headers=buyer.admin
    )
    assert refused.status_code == 422


def test_a_material_is_switched_off_and_back_on(acx: Acx, buyer: Buyer) -> None:
    created = item(acx, buyer, "STL-003")
    off = post(acx, buyer, f"/items/{created['id']}/deactivate")
    assert off.status_code == 200 and off.json()["status"] == "inactive"
    on = post(acx, buyer, f"/items/{created['id']}/activate")
    assert on.status_code == 200 and on.json()["status"] == "active"


def test_there_is_no_way_to_delete_a_material(acx: Acx, buyer: Buyer) -> None:
    created = item(acx, buyer, "STL-004")
    r = acx.client.request("DELETE", f"{API}/items/{created['id']}", headers=buyer.admin)
    assert r.status_code == 405


def test_search_filter_and_count(acx: Acx, buyer: Buyer) -> None:
    steel = category(acx, buyer, "STL", "Steel")
    cement = category(acx, buyer, "CEM", "Cement")
    item(acx, buyer, "STL-010", description="TMT bar 12 mm", category_id=steel["id"])
    item(acx, buyer, "STL-011", description="Plate 10 mm", category_id=steel["id"])
    item(acx, buyer, "CEM-010", description="OPC 53 grade", category_id=cement["id"])
    off = item(acx, buyer, "CEM-011", description="PPC bagged", category_id=cement["id"])
    post(acx, buyer, f"/items/{off['id']}/deactivate")

    everything = get(acx, buyer, "/items").json()
    assert everything["total"] == 4
    assert [i["item_code"] for i in everything["items"]] == [
        "CEM-010",
        "CEM-011",
        "STL-010",
        "STL-011",
    ]

    by_text = get(acx, buyer, "/items", search="tmt").json()  # letter case does not matter
    assert [i["item_code"] for i in by_text["items"]] == ["STL-010"]

    by_category = get(acx, buyer, "/items", category_id=cement["id"]).json()
    assert {i["item_code"] for i in by_category["items"]} == {"CEM-010", "CEM-011"}

    active_only = get(acx, buyer, "/items", status="active").json()
    assert active_only["total"] == 3
    assert "CEM-011" not in [i["item_code"] for i in active_only["items"]]


def test_the_catalogue_comes_in_pages(acx: Acx, buyer: Buyer) -> None:
    for n in range(5):
        item(acx, buyer, f"PG-{n}")
    first = get(acx, buyer, "/items", limit=2).json()
    assert [i["item_code"] for i in first["items"]] == ["PG-0", "PG-1"]
    assert first["next"] == {"after_code": "PG-1"}
    second = get(acx, buyer, "/items", limit=2, **first["next"]).json()
    assert [i["item_code"] for i in second["items"]] == ["PG-2", "PG-3"]
    last = get(acx, buyer, "/items", limit=2, **second["next"]).json()
    assert [i["item_code"] for i in last["items"]] == ["PG-4"] and last["next"] is None


def test_bad_query_values_are_refused(acx: Acx, buyer: Buyer) -> None:
    assert get(acx, buyer, "/items", status="retired").status_code == 422
    assert get(acx, buyer, "/items", limit=0).status_code == 422
    assert get(acx, buyer, "/items", limit=500).status_code == 422


def test_an_unknown_material_is_not_found(acx: Acx, buyer: Buyer) -> None:
    assert get(acx, buyer, f"/items/{uuid.uuid4()}").status_code == 404


# -- a material on a project -------------------------------------------------------------


@pytest.fixture
def projects_missing() -> Iterator[None]:
    """Nothing answers the project port, as before the projects module existed."""
    public.unregister_project_directory()
    yield
    wire_project_directory(get_registry())


def test_project_work_is_refused_while_the_projects_module_is_missing(
    acx: Acx, buyer: Buyer, projects_missing: None
) -> None:
    """No project lookup is invented, and no unchecked project id is stored."""
    created = item(acx, buyer, "STL-020")
    project_id = uuid.uuid4()
    listing = get(acx, buyer, f"/projects/{project_id}/items")
    assert listing.status_code == 503
    assert "projects module" in listing.text

    saved = acx.client.put(
        f"{API}/projects/{project_id}/items/{created['id']}",
        json={"tender_rate_paise": 6_500_000},
        headers=buyer.admin,
    )
    assert saved.status_code == 503
    with owner_engine().connect() as conn:
        stored = conn.execute(
            text("SELECT count(*) FROM material_project_lines WHERE org_id = :o"),
            {"o": buyer.org_id},
        ).scalar_one()
    assert stored == 0  # nothing was written


def test_a_material_is_assigned_to_a_project_with_its_rates(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    created = item(acx, buyer, "STL-021")
    project_id = uuid.uuid4()
    projects_available.append(project_id)

    saved = acx.client.put(
        f"{API}/projects/{project_id}/items/{created['id']}",
        json={
            "tender_rate_paise": 6_500_000,
            "capex_rate_paise": 6_200_000,
            "benchmark_rate_paise": 6_400_000,
            "approved_qty": "120.5000",
        },
        headers=buyer.admin,
    )
    assert saved.status_code == 200, saved.text
    line = saved.json()
    assert line["tender_rate_paise"] == 6_500_000
    assert line["capex_rate_paise"] == 6_200_000
    assert line["benchmark_rate_paise"] == 6_400_000
    assert line["benchmark_source"] == "manual"  # BRG-M8
    assert line["approved_qty"] == "120.5000"
    assert line["source"] == "manual"

    listed = get(acx, buyer, f"/projects/{project_id}/items").json()
    assert len(listed) == 1
    assert listed[0]["item_code"] == "STL-021"
    assert listed[0]["description"] == "TMT bar 12 mm"
    assert listed[0]["uom"] == "MT"


def test_the_same_material_has_its_own_rates_on_each_project(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    created = item(acx, buyer, "STL-022")
    first, second = uuid.uuid4(), uuid.uuid4()
    projects_available.extend([first, second])
    for project_id, rate in ((first, 6_500_000), (second, 7_100_000)):
        acx.client.put(
            f"{API}/projects/{project_id}/items/{created['id']}",
            json={"tender_rate_paise": rate},
            headers=buyer.admin,
        )
    assert get(acx, buyer, f"/projects/{first}/items").json()[0]["tender_rate_paise"] == 6_500_000
    assert get(acx, buyer, f"/projects/{second}/items").json()[0]["tender_rate_paise"] == 7_100_000


def test_assigning_the_same_material_twice_updates_one_line(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    created = item(acx, buyer, "STL-023")
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    path = f"{API}/projects/{project_id}/items/{created['id']}"
    acx.client.put(path, json={"tender_rate_paise": 1_000}, headers=buyer.admin)
    second = acx.client.put(path, json={"tender_rate_paise": 2_000}, headers=buyer.admin)
    assert second.status_code == 200 and second.json()["tender_rate_paise"] == 2_000
    assert len(get(acx, buyer, f"/projects/{project_id}/items").json()) == 1


def test_an_unknown_project_is_refused(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    created = item(acx, buyer, "STL-024")
    assert created["item_code"] == "STL-024"
    r = acx.client.put(
        f"{API}/projects/{uuid.uuid4()}/items/{created['id']}",
        json={"tender_rate_paise": 1_000},
        headers=buyer.admin,
    )
    assert r.status_code == 422 and "unknown project" in r.text


def test_a_person_without_access_to_the_project_is_refused(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    """A Super Admin covers the whole company; anybody else needs the project in scope."""
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    member_id, member = acx.member(buyer)
    with owner_engine().begin() as conn:
        for permission in ("materials.view", "materials.manage"):
            conn.execute(
                text(
                    "INSERT INTO user_permission_overrides (org_id, user_id, permission_id,"
                    " effect) VALUES (:o, :u, :p, 'grant')"
                ),
                {"o": buyer.org_id, "u": member_id, "p": permission},
            )
    refused = acx.client.get(f"{API}/projects/{project_id}/items", headers=member)
    assert refused.status_code == 403

    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO user_scopes (org_id, user_id, scope_type, scope_id)"
                " VALUES (:o, :u, 'project', :p)"
            ),
            {"o": buyer.org_id, "u": member_id, "p": project_id},
        )
    allowed = acx.client.get(f"{API}/projects/{project_id}/items", headers=member)
    assert allowed.status_code == 200


def test_bad_project_line_values_are_refused(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    created = item(acx, buyer, "STL-026")
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    path = f"{API}/projects/{project_id}/items/{created['id']}"

    def put(body: dict[str, Any]) -> int:
        return acx.client.put(path, json=body, headers=buyer.admin).status_code

    assert put({"tender_rate_paise": -1}) == 422
    assert put({"approved_qty": "-5"}) == 422
    assert put({"approved_qty": "1.000005"}) == 422
    assert put({"approved_qty": "not a number"}) == 422
    assert put({"source": "guesswork"}) == 422
    assert put({"benchmark_source": "market"}) == 422  # not a field anybody may set


def test_a_material_of_another_company_cannot_be_assigned(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    other = acx.buyer()
    acx.world.entitle(Org(other.org_id, OrgKind.BUYER), CAPABILITY)
    foreign = item(acx, other, "THEIRS-1")
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    r = acx.client.put(
        f"{API}/projects/{project_id}/items/{foreign['id']}",
        json={"tender_rate_paise": 1_000},
        headers=buyer.admin,
    )
    assert r.status_code == 404


# -- company isolation and the history log -----------------------------------------------


def test_one_company_never_sees_another_companys_catalogue(acx: Acx, buyer: Buyer) -> None:
    other = acx.buyer()
    acx.world.entitle(Org(other.org_id, OrgKind.BUYER), CAPABILITY)
    category(acx, buyer, "STL", "Steel")
    mine = item(acx, buyer, "MINE-1")

    assert get(acx, other, "/categories").json() == []
    listing = get(acx, other, "/items").json()
    assert listing["items"] == [] and listing["total"] == 0
    assert get(acx, other, f"/items/{mine['id']}").status_code == 404


def test_every_change_is_written_to_the_history_log(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    cat = category(acx, buyer, "STL", "Steel")
    created = item(acx, buyer, "STL-030", category_id=cat["id"])
    acx.client.patch(
        f"{API}/items/{created['id']}", json={"description": "Changed"}, headers=buyer.admin
    )
    post(acx, buyer, f"/items/{created['id']}/deactivate")
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    acx.client.put(
        f"{API}/projects/{project_id}/items/{created['id']}",
        json={"tender_rate_paise": 500},
        headers=buyer.admin,
    )

    actions = [a for a, _ in acx.audit(buyer.org_id) if a.startswith("materials.")]
    assert actions == [
        "materials.category_created",
        "materials.item_created",
        "materials.item_updated",
        "materials.item_status_changed",
        "materials.project_line_set",
    ]
    data = dict(acx.audit(buyer.org_id))
    assert data["materials.item_status_changed"]["after"] == "inactive"
    line_change = data["materials.project_line_set"]["changed"]["tender_rate_paise"]
    assert line_change == {"before": None, "after": 500}


def test_the_service_refuses_project_work_without_a_directory(
    acx: Acx, buyer: Buyer, projects_missing: None
) -> None:
    """The same refusal reaches a module that calls the service directly."""
    assert public.project_directory_available() is False
    with pytest.raises(service.ProjectsUnavailable, match="projects module"):
        from app.core.db import tenant_session
        from app.core.principal import Principal

        actor = Principal(user_id=buyer.admin_id, org_id=buyer.org_id, org_kind=OrgKind.BUYER)
        with tenant_session(
            org_id=buyer.org_id, org_kind=OrgKind.BUYER, user_id=buyer.admin_id
        ) as db:
            service.ensure_project(db, actor, uuid.uuid4())
