"""Service Master, Phase 1: the catalogue tables, the endpoints and the events.

A service is not a product: the tests check that it keeps a scope of work, a unit and a SAC
code, and that nothing material-specific (HSN, brands, stock) appears. Also covered: the
licence and the two permissions, company isolation, the project safeguard while the projects
module is absent, the history log and the three published events.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind, Principal
from app.core.registry_state import get_registry
from app.main import build_registry, wire_project_directory
from app.modules.services import public, service
from tests.access_harness import Acx, Buyer
from tests.conftest import EXTRA, Org

API = "/api/v1/services"
CAPABILITY = "services.catalogue"
TABLES = ("service_categories", "service_items", "service_project_lines")
CREATED = "services.item_created"
UPDATED = "services.item_updated"
LINE_CHANGED = "services.project_line_changed"


@pytest.fixture
def buyer(acx: Acx) -> Buyer:
    """A licensed company whose Super Admin may view and manage (ADR-0016, rule 5)."""
    b = acx.buyer()
    acx.world.entitle(Org(b.org_id, OrgKind.BUYER), CAPABILITY)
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


def category(acx: Acx, b: Buyer, code: str = "CIV", name: str = "Civil works") -> dict[str, Any]:
    r = post(acx, b, "/categories", {"code": code, "name": name})
    assert r.status_code == 201, r.text
    return dict(r.json())


def item(acx: Acx, b: Buyer, code: str = "SRV-001", **extra: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "service_code": code,
        "title": extra.pop("title", "Shuttering and de-shuttering"),
        "unit": extra.pop("unit", "sqm"),
    }
    body.update(extra)
    r = post(acx, b, "/items", body)
    assert r.status_code == 201, r.text
    return dict(r.json())


def events(org_id: uuid.UUID, event_type: str | None = None) -> list[dict[str, Any]]:
    with owner_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT event_type, event_version, payload FROM outbox_events"
                " WHERE org_id = :o AND module = 'services'"
                " AND (CAST(:t AS varchar) IS NULL OR event_type = :t) ORDER BY id"
            ),
            {"o": org_id, "t": event_type},
        ).all()
    return [{"type": r.event_type, "version": r.event_version, **r.payload} for r in rows]


# -- the module is installed properly ----------------------------------------------------


def test_the_module_is_registered_as_a_licensable_module() -> None:
    registry = build_registry(EXTRA)
    assert "services" in registry.modules
    manifest = registry.modules["services"].manifest
    assert manifest.kind.value == "optional"
    assert [c.id for c in manifest.capabilities] == [CAPABILITY]
    assert manifest.capabilities[0].default is True
    assert set(TABLES) <= set(manifest.owns_tables)  # Phase 2 adds two more
    assert [p.id for p in manifest.permissions] == ["services.view", "services.manage"]
    assert list(manifest.events_published) == [CREATED, UPDATED, LINE_CHANGED]


def test_services_do_not_depend_on_materials() -> None:
    """A customer may license services without materials, so neither needs the other."""
    manifest = build_registry(EXTRA).modules["services"].manifest
    assert "materials" not in manifest.depends_on


def test_the_three_tables_have_forced_row_level_security(world: Any) -> None:
    with owner_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class"
                " WHERE relname = ANY(:t)"
            ),
            {"t": list(TABLES)},
        ).all()
    assert len(rows) == 3
    assert all(r.relrowsecurity and r.relforcerowsecurity for r in rows)


def test_a_service_table_has_no_product_columns(world: Any) -> None:
    """A service has no HSN code, no brands and no stock."""
    with owner_engine().connect() as conn:
        columns = set(
            conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns"
                    " WHERE table_name = 'service_items'"
                )
            ).scalars()
        )
    assert {"service_code", "title", "scope_of_work", "unit", "sac_code", "status"} <= columns
    assert not {"hsn_code", "approved_brands", "specification"} & columns


def test_nothing_can_be_deleted_by_the_application(acx: Acx, buyer: Buyer) -> None:
    created = item(acx, buyer, "SRV-DEL")
    for table in TABLES:
        with pytest.raises(ProgrammingError, match="permission denied"):
            with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER) as db:
                db.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - fixed table list
    assert get(acx, buyer, f"/items/{created['id']}").status_code == 200


# -- licence and permissions -------------------------------------------------------------


def test_a_company_without_the_licence_sees_nothing(acx: Acx) -> None:
    b = acx.buyer()  # not entitled
    assert get(acx, b, "/items").status_code == 404
    assert get(acx, b, "/categories").status_code == 404
    assert (
        post(acx, b, "/items", {"service_code": "X", "title": "t", "unit": "Nos"}).status_code
        == 404
    )


def test_the_super_admin_holds_both_permissions(acx: Acx, buyer: Buyer) -> None:
    held = acx.perms(buyer, buyer.admin_id)
    assert "services.view" in held and "services.manage" in held


def test_a_member_without_permission_is_refused(acx: Acx, buyer: Buyer) -> None:
    member_id, member = acx.member(buyer)
    assert "services.view" not in acx.perms(buyer, member_id)
    assert acx.client.get(f"{API}/items", headers=member).status_code == 403
    assert (
        acx.client.post(
            f"{API}/items",
            json={"service_code": "A-1", "title": "t", "unit": "Nos"},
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
    created = category(acx, buyer, "ELE", "Electrical works")
    assert created["code"] == "ELE" and created["source"] == "organisation"
    assert [c["code"] for c in get(acx, buyer, "/categories").json()] == ["ELE"]
    renamed = acx.client.patch(
        f"{API}/categories/{created['id']}",
        json={"name": "Electrical and instrumentation"},
        headers=buyer.admin,
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Electrical and instrumentation"
    assert renamed.json()["code"] == "ELE"


def test_a_category_code_is_used_once(acx: Acx, buyer: Buyer) -> None:
    category(acx, buyer, "CIV")
    again = post(acx, buyer, "/categories", {"code": "CIV", "name": "Again"})
    assert again.status_code == 422 and "already used" in again.text


def test_no_reference_categories_are_seeded(acx: Acx, buyer: Buyer) -> None:
    """Who owns the shared taxonomy is still open (BRG-O2), so nothing is seeded."""
    assert get(acx, buyer, "/categories").json() == []


# -- the catalogue -----------------------------------------------------------------------


def test_a_service_is_added_and_read_back(acx: Acx, buyer: Buyer) -> None:
    cat = category(acx, buyer)
    created = item(
        acx,
        buyer,
        "SRV-010",
        title="Shuttering and de-shuttering",
        unit="sqm",
        scope_of_work="Supply, erect, align and strip formwork for columns and beams.",
        category_id=cat["id"],
        sac_code="995454",
    )
    assert created["service_code"] == "SRV-010"
    assert created["title"] == "Shuttering and de-shuttering"
    assert created["scope_of_work"].startswith("Supply, erect")
    assert created["unit"] == "sqm"
    assert created["sac_code"] == "995454"
    assert created["category_id"] == cat["id"]
    assert created["status"] == "active"
    assert created["created_by"] == str(buyer.admin_id)
    assert get(acx, buyer, f"/items/{created['id']}").json() == created


def test_a_service_code_is_used_once_per_company(acx: Acx, buyer: Buyer) -> None:
    item(acx, buyer, "SRV-011")
    again = post(acx, buyer, "/items", {"service_code": "SRV-011", "title": "t", "unit": "Nos"})
    assert again.status_code == 422 and "already used" in again.text


def test_a_service_code_is_never_generated(acx: Acx, buyer: Buyer) -> None:
    """BRG-M1: the scheme is undecided, so the caller must supply the code."""
    assert post(acx, buyer, "/items", {"title": "No code", "unit": "Nos"}).status_code == 422


def test_bad_service_values_are_refused(acx: Acx, buyer: Buyer) -> None:
    def add(**body: Any) -> int:
        return post(acx, buyer, "/items", body).status_code

    assert add(service_code="A-1", title="  ", unit="Nos") == 422
    assert add(service_code="A-1", title="t", unit=" ") == 422
    assert add(service_code="A-1", title="t", unit="Nos", sac_code="99A454") == 422
    assert add(service_code="A-1", title="t", unit="Nos", category_id=str(uuid.uuid4())) == 404
    assert add(service_code="A-1", title="t", unit="Nos", hsn_code="7308") == 422
    assert add(service_code="A-1", title="t", unit="Nos", unknown_field=1) == 422


def test_a_sac_code_of_digits_is_accepted_and_may_be_left_out(acx: Acx, buyer: Buyer) -> None:
    """BRG-M4: digits only is agreed; the exact length is still to be confirmed."""
    item(acx, buyer, "S-1", sac_code="9954")
    item(acx, buyer, "S-2", sac_code="995454")
    item(acx, buyer, "S-3")
    codes = [i["service_code"] for i in get(acx, buyer, "/items").json()["items"]]
    assert codes == ["S-1", "S-2", "S-3"]


def test_a_service_is_edited_but_its_code_stays(acx: Acx, buyer: Buyer) -> None:
    created = item(acx, buyer, "SRV-012")
    r = acx.client.patch(
        f"{API}/items/{created['id']}",
        json={"title": "Formwork for slabs", "scope_of_work": "Slab soffit only."},
        headers=buyer.admin,
    )
    assert r.status_code == 200
    assert r.json()["title"] == "Formwork for slabs"
    assert r.json()["scope_of_work"] == "Slab soffit only."
    assert r.json()["service_code"] == "SRV-012"
    refused = acx.client.patch(
        f"{API}/items/{created['id']}", json={"service_code": "SRV-999"}, headers=buyer.admin
    )
    assert refused.status_code == 422


def test_a_service_is_switched_off_and_back_on(acx: Acx, buyer: Buyer) -> None:
    created = item(acx, buyer, "SRV-013")
    off = post(acx, buyer, f"/items/{created['id']}/deactivate")
    assert off.status_code == 200 and off.json()["status"] == "inactive"
    on = post(acx, buyer, f"/items/{created['id']}/activate")
    assert on.status_code == 200 and on.json()["status"] == "active"


def test_there_is_no_way_to_delete_a_service(acx: Acx, buyer: Buyer) -> None:
    created = item(acx, buyer, "SRV-014")
    r = acx.client.request("DELETE", f"{API}/items/{created['id']}", headers=buyer.admin)
    assert r.status_code == 405


def test_search_filter_and_count(acx: Acx, buyer: Buyer) -> None:
    civil = category(acx, buyer, "CIV", "Civil works")
    electrical = category(acx, buyer, "ELE", "Electrical works")
    item(acx, buyer, "CIV-001", title="Shuttering", category_id=civil["id"])
    item(acx, buyer, "CIV-002", title="Plastering", category_id=civil["id"])
    item(
        acx,
        buyer,
        "ELE-001",
        title="Cable laying",
        scope_of_work="LT cable pulling and glanding",
        category_id=electrical["id"],
    )
    off = item(acx, buyer, "ELE-002", title="Earthing", category_id=electrical["id"])
    post(acx, buyer, f"/items/{off['id']}/deactivate")

    everything = get(acx, buyer, "/items").json()
    assert everything["total"] == 4
    assert [i["service_code"] for i in everything["items"]] == [
        "CIV-001",
        "CIV-002",
        "ELE-001",
        "ELE-002",
    ]
    by_title = get(acx, buyer, "/items", search="plaster").json()
    assert [i["service_code"] for i in by_title["items"]] == ["CIV-002"]
    by_scope = get(acx, buyer, "/items", search="glanding").json()
    assert [i["service_code"] for i in by_scope["items"]] == ["ELE-001"]
    by_category = get(acx, buyer, "/items", category_id=civil["id"]).json()
    assert {i["service_code"] for i in by_category["items"]} == {"CIV-001", "CIV-002"}
    active_only = get(acx, buyer, "/items", status="active").json()
    assert active_only["total"] == 3


def test_the_catalogue_comes_in_pages(acx: Acx, buyer: Buyer) -> None:
    for n in range(5):
        item(acx, buyer, f"PG-{n}")
    first = get(acx, buyer, "/items", limit=2).json()
    assert [i["service_code"] for i in first["items"]] == ["PG-0", "PG-1"]
    second = get(acx, buyer, "/items", limit=2, **first["next"]).json()
    assert [i["service_code"] for i in second["items"]] == ["PG-2", "PG-3"]
    last = get(acx, buyer, "/items", limit=2, **second["next"]).json()
    assert [i["service_code"] for i in last["items"]] == ["PG-4"] and last["next"] is None


def test_bad_query_values_are_refused(acx: Acx, buyer: Buyer) -> None:
    assert get(acx, buyer, "/items", status="retired").status_code == 422
    assert get(acx, buyer, "/items", limit=0).status_code == 422
    assert get(acx, buyer, "/items", limit=500).status_code == 422
    assert get(acx, buyer, f"/items/{uuid.uuid4()}").status_code == 404


# -- a service on a project --------------------------------------------------------------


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
    created = item(acx, buyer, "SRV-020")
    project_id = uuid.uuid4()
    listing = get(acx, buyer, f"/projects/{project_id}/items")
    assert listing.status_code == 503 and "projects module" in listing.text
    saved = acx.client.put(
        f"{API}/projects/{project_id}/items/{created['id']}",
        json={"tender_rate_paise": 45000},
        headers=buyer.admin,
    )
    assert saved.status_code == 503
    with owner_engine().connect() as conn:
        stored = conn.execute(
            text("SELECT count(*) FROM service_project_lines WHERE org_id = :o"),
            {"o": buyer.org_id},
        ).scalar_one()
    assert stored == 0


def test_a_service_is_put_on_a_project_with_its_rates(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    created = item(acx, buyer, "SRV-021")
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    saved = acx.client.put(
        f"{API}/projects/{project_id}/items/{created['id']}",
        json={
            "tender_rate_paise": 45000,
            "capex_rate_paise": 43000,
            "approved_qty": "1250.5000",
        },
        headers=buyer.admin,
    )
    assert saved.status_code == 200, saved.text
    line = saved.json()
    assert line["tender_rate_paise"] == 45000
    assert line["capex_rate_paise"] == 43000
    assert line["approved_qty"] == "1250.5000"
    assert line["source"] == "manual"
    # A service line carries no benchmark rate: that belongs to materials.
    assert "benchmark_rate_paise" not in line

    listed = get(acx, buyer, f"/projects/{project_id}/items").json()
    assert len(listed) == 1
    assert listed[0]["service_code"] == "SRV-021"
    assert listed[0]["title"] == "Shuttering and de-shuttering"
    assert listed[0]["unit"] == "sqm"


def test_the_same_service_has_its_own_rates_on_each_project(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    created = item(acx, buyer, "SRV-022")
    first, second = uuid.uuid4(), uuid.uuid4()
    projects_available.extend([first, second])
    for project_id, rate in ((first, 45000), (second, 52000)):
        acx.client.put(
            f"{API}/projects/{project_id}/items/{created['id']}",
            json={"tender_rate_paise": rate},
            headers=buyer.admin,
        )
    assert get(acx, buyer, f"/projects/{first}/items").json()[0]["tender_rate_paise"] == 45000
    assert get(acx, buyer, f"/projects/{second}/items").json()[0]["tender_rate_paise"] == 52000


def test_putting_the_same_service_twice_updates_one_line(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    created = item(acx, buyer, "SRV-023")
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    path = f"{API}/projects/{project_id}/items/{created['id']}"
    acx.client.put(path, json={"tender_rate_paise": 1000}, headers=buyer.admin)
    second = acx.client.put(path, json={"tender_rate_paise": 2000}, headers=buyer.admin)
    assert second.status_code == 200 and second.json()["tender_rate_paise"] == 2000
    assert len(get(acx, buyer, f"/projects/{project_id}/items").json()) == 1


def test_an_unknown_project_is_refused(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    created = item(acx, buyer, "SRV-024")
    r = acx.client.put(
        f"{API}/projects/{uuid.uuid4()}/items/{created['id']}",
        json={"tender_rate_paise": 1000},
        headers=buyer.admin,
    )
    assert r.status_code == 422 and "unknown project" in r.text


def test_a_person_without_access_to_the_project_is_refused(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    member_id, member = acx.member(buyer)
    with owner_engine().begin() as conn:
        for permission in ("services.view", "services.manage"):
            conn.execute(
                text(
                    "INSERT INTO user_permission_overrides (org_id, user_id, permission_id,"
                    " effect) VALUES (:o, :u, :p, 'grant')"
                ),
                {"o": buyer.org_id, "u": member_id, "p": permission},
            )
    assert acx.client.get(f"{API}/projects/{project_id}/items", headers=member).status_code == 403
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO user_scopes (org_id, user_id, scope_type, scope_id)"
                " VALUES (:o, :u, 'project', :p)"
            ),
            {"o": buyer.org_id, "u": member_id, "p": project_id},
        )
    assert acx.client.get(f"{API}/projects/{project_id}/items", headers=member).status_code == 200


def test_bad_project_line_values_are_refused(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    created = item(acx, buyer, "SRV-026")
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
    assert put({"benchmark_rate_paise": 100}) == 422  # not a field a service line has


def test_no_approved_scope_value_is_offered(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    """BRG-M6 is still open, so no scope value or balance is worked out anywhere."""
    created = item(acx, buyer, "SRV-027")
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    acx.client.put(
        f"{API}/projects/{project_id}/items/{created['id']}",
        json={"capex_rate_paise": 43000, "approved_qty": "100"},
        headers=buyer.admin,
    )
    line = get(acx, buyer, f"/projects/{project_id}/items").json()[0]
    assert not any(
        key in line for key in ("approved_value_paise", "balance_to_award", "scope_value")
    )


# -- company isolation --------------------------------------------------------------------


def test_one_company_never_sees_another_companys_catalogue(acx: Acx, buyer: Buyer) -> None:
    other = acx.buyer()
    acx.world.entitle(Org(other.org_id, OrgKind.BUYER), CAPABILITY)
    category(acx, buyer, "CIV")
    mine = item(acx, buyer, "MINE-1")
    assert get(acx, other, "/categories").json() == []
    listing = get(acx, other, "/items").json()
    assert listing["items"] == [] and listing["total"] == 0
    assert get(acx, other, f"/items/{mine['id']}").status_code == 404


def test_a_service_of_another_company_cannot_be_put_on_a_project(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    other = acx.buyer()
    acx.world.entitle(Org(other.org_id, OrgKind.BUYER), CAPABILITY)
    foreign = item(acx, other, "THEIRS-1")
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    r = acx.client.put(
        f"{API}/projects/{project_id}/items/{foreign['id']}",
        json={"tender_rate_paise": 1000},
        headers=buyer.admin,
    )
    assert r.status_code == 404


def test_the_database_refuses_a_row_planted_in_another_company(acx: Acx, buyer: Buyer) -> None:
    other = acx.buyer()
    with pytest.raises(DBAPIError, match="row-level security"):
        with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER) as db:
            db.execute(
                text(
                    "INSERT INTO service_items (id, org_id, service_code, title, unit)"
                    " VALUES (:i, :o, 'PLANTED', 'Planted', 'Nos')"
                ),
                {"i": uuid.uuid4(), "o": other.org_id},
            )


def test_a_service_cannot_use_another_companys_category(acx: Acx, buyer: Buyer) -> None:
    other = acx.buyer()
    acx.world.entitle(Org(other.org_id, OrgKind.BUYER), CAPABILITY)
    foreign = category(acx, other, "THEIRS")
    with pytest.raises(IntegrityError, match="fk_service_items_category"):
        with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER) as db:
            db.execute(
                text(
                    "INSERT INTO service_items (id, org_id, service_code, title, unit,"
                    " category_id) VALUES (:i, :o, 'X-1', 'Mine', 'Nos', :c)"
                ),
                {"i": uuid.uuid4(), "o": buyer.org_id, "c": foreign["id"]},
            )


# -- the history log and the events -------------------------------------------------------


def test_every_change_is_written_to_the_history_log(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    cat = category(acx, buyer, "CIV")
    created = item(acx, buyer, "SRV-030", category_id=cat["id"])
    acx.client.patch(f"{API}/items/{created['id']}", json={"title": "Changed"}, headers=buyer.admin)
    post(acx, buyer, f"/items/{created['id']}/deactivate")
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    acx.client.put(
        f"{API}/projects/{project_id}/items/{created['id']}",
        json={"tender_rate_paise": 500},
        headers=buyer.admin,
    )
    actions = [a for a, _ in acx.audit(buyer.org_id) if a.startswith("services.")]
    assert actions == [
        "services.category_created",
        "services.item_created",
        "services.item_updated",
        "services.item_status_changed",
        "services.project_line_set",
    ]


def test_the_three_events_are_published(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    created = item(acx, buyer, "SRV-031", sac_code="995454")
    first = events(buyer.org_id, CREATED)
    assert len(first) == 1
    assert first[0]["version"] == 1
    assert first[0]["org_id"] == str(buyer.org_id)
    assert first[0]["service_code"] == "SRV-031"
    assert first[0]["sac_code"] == "995454"
    assert first[0]["unit"] == "sqm"

    acx.client.patch(f"{API}/items/{created['id']}", json={"unit": "cum"}, headers=buyer.admin)
    post(acx, buyer, f"/items/{created['id']}/deactivate")
    updates = events(buyer.org_id, UPDATED)
    assert [e["reason"] for e in updates] == ["edited", "deactivated"]
    assert updates[0]["changed"] == {"unit": {"before": "sqm", "after": "cum"}}

    project_id = uuid.uuid4()
    projects_available.append(project_id)
    acx.client.put(
        f"{API}/projects/{project_id}/items/{created['id']}",
        json={"tender_rate_paise": 45000},
        headers=buyer.admin,
    )
    lines = events(buyer.org_id, LINE_CHANGED)
    assert len(lines) == 1
    assert lines[0]["project_id"] == str(project_id)
    assert lines[0]["added"] is True
    assert lines[0]["changed"]["tender_rate_paise"] == {"before": None, "after": 45000}


def test_nothing_is_published_for_an_unchanged_record(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    created = item(acx, buyer, "SRV-032", title="Same title")
    acx.client.patch(
        f"{API}/items/{created['id']}", json={"title": "Same title"}, headers=buyer.admin
    )
    post(acx, buyer, f"/items/{created['id']}/activate")  # already active
    assert events(buyer.org_id, UPDATED) == []

    project_id = uuid.uuid4()
    projects_available.append(project_id)
    path = f"{API}/projects/{project_id}/items/{created['id']}"
    body = {"tender_rate_paise": 1000, "approved_qty": "5"}
    acx.client.put(path, json=body, headers=buyer.admin)
    acx.client.put(path, json=body, headers=buyer.admin)
    assert len(events(buyer.org_id, LINE_CHANGED)) == 1


def test_a_rolled_back_change_leaves_no_event(acx: Acx, buyer: Buyer) -> None:
    actor = Principal(user_id=buyer.admin_id, org_id=buyer.org_id, org_kind=OrgKind.BUYER)
    with pytest.raises(RuntimeError, match="stop here"):
        with tenant_session(
            org_id=buyer.org_id, org_kind=OrgKind.BUYER, user_id=buyer.admin_id
        ) as db:
            service.create_item(db, actor, service_code="ROLL-1", title="Will not last", unit="Nos")
            raise RuntimeError("stop here")
    assert events(buyer.org_id) == []
    assert get(acx, buyer, "/items").json()["total"] == 0


def test_a_refused_change_leaves_no_event(acx: Acx, buyer: Buyer) -> None:
    item(acx, buyer, "DUP-1")
    before = len(events(buyer.org_id))
    again = post(acx, buyer, "/items", {"service_code": "DUP-1", "title": "t", "unit": "Nos"})
    assert again.status_code == 422
    assert len(events(buyer.org_id)) == before


def test_each_event_belongs_to_the_company_that_caused_it(acx: Acx, buyer: Buyer) -> None:
    other = acx.buyer()
    acx.world.entitle(Org(other.org_id, OrgKind.BUYER), CAPABILITY)
    item(acx, buyer, "MINE-9")
    item(acx, other, "THEIRS-9")
    assert [e["service_code"] for e in events(buyer.org_id)] == ["MINE-9"]
    assert [e["service_code"] for e in events(other.org_id)] == ["THEIRS-9"]


def test_the_public_reads_are_available_to_a_module(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    created = item(acx, buyer, "PUB-1")
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    acx.client.put(
        f"{API}/projects/{project_id}/items/{created['id']}",
        json={"tender_rate_paise": 100},
        headers=buyer.admin,
    )
    actor = Principal(user_id=buyer.admin_id, org_id=buyer.org_id, org_kind=OrgKind.BUYER)
    with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER, user_id=buyer.admin_id) as db:
        assert public.get_item(db, uuid.UUID(created["id"]))["service_code"] == "PUB-1"
        assert len(public.project_items(db, actor, project_id)) == 1
