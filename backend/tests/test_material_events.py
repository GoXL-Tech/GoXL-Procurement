"""Material Master: the three versioned events other modules will listen to.

Each one is written to the transactional outbox in the **same transaction** as the change
that caused it, so an event exists only if that change was committed. Nothing consumes them
yet and no relay delivers them: these tests read the outbox directly.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind, Principal
from app.core.registry_state import get_registry
from app.main import wire_project_directory
from app.modules.materials import public, service
from tests.access_harness import Acx, Buyer
from tests.conftest import Org

API = "/api/v1/materials"
CAPABILITY = "materials.catalogue"
CREATED = "materials.item_created"
UPDATED = "materials.item_updated"
LINE_CHANGED = "materials.project_line_changed"


@pytest.fixture
def buyer(acx: Acx) -> Buyer:
    b = acx.buyer()
    acx.world.entitle(Org(b.org_id, OrgKind.BUYER), CAPABILITY)
    return b


@pytest.fixture
def projects_available() -> Iterator[list[uuid.UUID]]:
    known: list[uuid.UUID] = []

    def check(db: Session, org_id: uuid.UUID, project_id: uuid.UUID) -> bool:
        return project_id in known

    public.register_project_directory(check)
    yield known
    wire_project_directory(get_registry())


def events(org_id: uuid.UUID, event_type: str | None = None) -> list[dict[str, Any]]:
    """Every event of this company, oldest first."""
    with owner_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT event_type, event_version, payload FROM outbox_events"
                " WHERE org_id = :o AND module = 'materials'"
                " AND (CAST(:t AS varchar) IS NULL OR event_type = :t) ORDER BY id"
            ),
            {"o": org_id, "t": event_type},
        ).all()
    return [{"type": r.event_type, "version": r.event_version, **r.payload} for r in rows]


def item(acx: Acx, b: Buyer, code: str, **extra: Any) -> dict[str, Any]:
    body = {"item_code": code, "description": extra.pop("description", "TMT bar"), "uom": "MT"}
    body.update(extra)
    r = acx.client.post(f"{API}/items", json=body, headers=b.admin)
    assert r.status_code == 201, r.text
    return dict(r.json())


# -- adding a material --------------------------------------------------------------------


def test_adding_a_material_publishes_one_event(acx: Acx, buyer: Buyer) -> None:
    created = item(acx, buyer, "EV-1", hsn_code="7308")
    published = events(buyer.org_id, CREATED)
    assert len(published) == 1
    event = published[0]
    assert event["version"] == 1
    assert event["org_id"] == str(buyer.org_id)
    assert event["item_id"] == created["id"]
    assert event["item_code"] == "EV-1"
    assert event["description"] == "TMT bar"
    assert event["uom"] == "MT"
    assert event["hsn_code"] == "7308"
    assert event["status"] == "active"
    assert event["source"] == "manual" and event["source_ref"] is None


def test_a_material_from_a_confirmed_import_publishes_its_event_too(acx: Acx, buyer: Buyer) -> None:
    sheet = b"item_code,description,uom\nIMP-1,From a sheet,MT\nIMP-2,Also,Nos\n"
    upload = acx.client.post(
        f"{API}/imports",
        files={"file": ("materials.csv", sheet, "text/csv")},
        data={"kind": "items"},
        headers=buyer.admin,
    )
    assert upload.status_code == 201
    assert events(buyer.org_id, CREATED) == []  # nothing applied, so nothing published

    import_id = upload.json()["id"]
    assert (
        acx.client.post(f"{API}/imports/{import_id}/confirm", headers=buyer.admin).status_code
        == 200
    )
    published = events(buyer.org_id, CREATED)
    assert [e["item_code"] for e in published] == ["IMP-1", "IMP-2"]
    assert {e["source"] for e in published} == {"import"}
    assert {e["source_ref"] for e in published} == {import_id}


def test_a_cancelled_import_publishes_nothing(acx: Acx, buyer: Buyer) -> None:
    upload = acx.client.post(
        f"{API}/imports",
        files={"file": ("x.csv", b"item_code,description,uom\nNO-1,Nope,MT\n", "text/csv")},
        data={"kind": "items"},
        headers=buyer.admin,
    )
    acx.client.post(f"{API}/imports/{upload.json()['id']}/cancel", headers=buyer.admin)
    assert events(buyer.org_id) == []


# -- editing, switching off and on --------------------------------------------------------


def test_editing_a_material_publishes_what_changed(acx: Acx, buyer: Buyer) -> None:
    created = item(acx, buyer, "EV-2")
    r = acx.client.patch(
        f"{API}/items/{created['id']}",
        json={"description": "TMT bar 16 mm", "uom": "Nos"},
        headers=buyer.admin,
    )
    assert r.status_code == 200
    published = events(buyer.org_id, UPDATED)
    assert len(published) == 1
    event = published[0]
    assert event["item_id"] == created["id"]
    assert event["item_code"] == "EV-2"
    assert event["reason"] == "edited"
    assert event["changed"] == {
        "description": {"before": "TMT bar", "after": "TMT bar 16 mm"},
        "uom": {"before": "MT", "after": "Nos"},
    }


def test_sending_the_same_values_again_publishes_nothing(acx: Acx, buyer: Buyer) -> None:
    created = item(acx, buyer, "EV-3", description="Unchanged")
    acx.client.patch(
        f"{API}/items/{created['id']}", json={"description": "Unchanged"}, headers=buyer.admin
    )
    assert events(buyer.org_id, UPDATED) == []


def test_switching_a_material_off_and_on_publishes_the_reason(acx: Acx, buyer: Buyer) -> None:
    created = item(acx, buyer, "EV-4")
    acx.client.post(f"{API}/items/{created['id']}/deactivate", headers=buyer.admin)
    acx.client.post(f"{API}/items/{created['id']}/activate", headers=buyer.admin)
    published = events(buyer.org_id, UPDATED)
    assert [e["reason"] for e in published] == ["deactivated", "activated"]
    assert published[0]["changed"] == {"status": {"before": "active", "after": "inactive"}}
    assert published[1]["status"] == "active"


def test_switching_to_the_status_it_already_has_publishes_nothing(acx: Acx, buyer: Buyer) -> None:
    created = item(acx, buyer, "EV-5")
    acx.client.post(f"{API}/items/{created['id']}/activate", headers=buyer.admin)
    assert events(buyer.org_id, UPDATED) == []


# -- a material on a project --------------------------------------------------------------


def test_assigning_a_material_to_a_project_publishes_an_event(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    created = item(acx, buyer, "EV-6")
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    r = acx.client.put(
        f"{API}/projects/{project_id}/items/{created['id']}",
        json={"tender_rate_paise": 650000, "approved_qty": "100"},
        headers=buyer.admin,
    )
    assert r.status_code == 200
    published = events(buyer.org_id, LINE_CHANGED)
    assert len(published) == 1
    event = published[0]
    assert event["version"] == 1
    assert event["project_id"] == str(project_id)
    assert event["item_id"] == created["id"]
    assert event["item_code"] == "EV-6"
    assert event["added"] is True
    assert event["changed"]["tender_rate_paise"] == {"before": None, "after": 650000}
    assert event["changed"]["approved_qty"]["after"] == "100.0000"


def test_changing_a_rate_publishes_only_what_changed(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    created = item(acx, buyer, "EV-7")
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    path = f"{API}/projects/{project_id}/items/{created['id']}"
    acx.client.put(
        path, json={"tender_rate_paise": 100, "capex_rate_paise": 200}, headers=buyer.admin
    )
    acx.client.put(
        path, json={"tender_rate_paise": 150, "capex_rate_paise": 200}, headers=buyer.admin
    )
    published = events(buyer.org_id, LINE_CHANGED)
    assert len(published) == 2
    assert published[1]["added"] is False
    assert published[1]["changed"] == {"tender_rate_paise": {"before": 100, "after": 150}}


def test_sending_the_same_rates_again_publishes_nothing(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    created = item(acx, buyer, "EV-8")
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    path = f"{API}/projects/{project_id}/items/{created['id']}"
    body = {"tender_rate_paise": 100, "approved_qty": "5"}
    acx.client.put(path, json=body, headers=buyer.admin)
    acx.client.put(path, json=body, headers=buyer.admin)
    assert len(events(buyer.org_id, LINE_CHANGED)) == 1


def test_imported_project_rates_publish_their_events(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    item(acx, buyer, "EV-9")
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    upload = acx.client.post(
        f"{API}/imports",
        files={"file": ("rates.csv", b"item_code,tender_rate_paise\nEV-9,650000\n", "text/csv")},
        data={"kind": "project_lines", "project_id": str(project_id)},
        headers=buyer.admin,
    )
    assert upload.status_code == 201
    acx.client.post(f"{API}/imports/{upload.json()['id']}/confirm", headers=buyer.admin)
    published = events(buyer.org_id, LINE_CHANGED)
    assert len(published) == 1
    assert published[0]["source"] == "import"
    assert published[0]["item_code"] == "EV-9"


# -- a change that is rolled back leaves no event -----------------------------------------


def test_a_rolled_back_change_leaves_no_event(acx: Acx, buyer: Buyer) -> None:
    """The event is written in the same transaction, so it disappears with the change."""
    actor = Principal(user_id=buyer.admin_id, org_id=buyer.org_id, org_kind=OrgKind.BUYER)
    with pytest.raises(RuntimeError, match="stop here"):
        with tenant_session(
            org_id=buyer.org_id, org_kind=OrgKind.BUYER, user_id=buyer.admin_id
        ) as db:
            service.create_item(
                db, actor, item_code="ROLL-1", description="Will not last", uom="MT"
            )
            raise RuntimeError("stop here")  # the transaction is rolled back

    assert events(buyer.org_id) == []
    listed = acx.client.get(f"{API}/items", headers=buyer.admin).json()
    assert listed["total"] == 0  # neither the material nor its event survived


def test_a_refused_change_leaves_no_event(acx: Acx, buyer: Buyer) -> None:
    item(acx, buyer, "DUP-1")
    before = len(events(buyer.org_id))
    again = acx.client.post(
        f"{API}/items",
        json={"item_code": "DUP-1", "description": "Same code", "uom": "MT"},
        headers=buyer.admin,
    )
    assert again.status_code == 422
    assert len(events(buyer.org_id)) == before


# -- one company's events are its own -----------------------------------------------------


def test_each_event_belongs_to_the_company_that_caused_it(acx: Acx, buyer: Buyer) -> None:
    other = acx.buyer()
    acx.world.entitle(Org(other.org_id, OrgKind.BUYER), CAPABILITY)
    item(acx, buyer, "MINE-1")
    item(acx, other, "THEIRS-1")

    mine = events(buyer.org_id)
    theirs = events(other.org_id)
    assert [e["item_code"] for e in mine] == ["MINE-1"]
    assert [e["item_code"] for e in theirs] == ["THEIRS-1"]
    assert all(e["org_id"] == str(buyer.org_id) for e in mine)
    assert all(e["org_id"] == str(other.org_id) for e in theirs)


def test_a_company_sees_only_its_own_events_through_the_application(acx: Acx, buyer: Buyer) -> None:
    """Row-level security on the outbox, checked the way a future relay would read it."""
    other = acx.buyer()
    acx.world.entitle(Org(other.org_id, OrgKind.BUYER), CAPABILITY)
    item(acx, buyer, "SEE-1")
    with tenant_session(org_id=other.org_id, org_kind=OrgKind.BUYER) as db:
        visible = db.execute(
            text("SELECT count(*) FROM outbox_events WHERE module = 'materials'")
        ).scalar_one()
    assert visible == 0


def test_the_module_declares_the_three_events() -> None:
    from app.main import build_registry
    from tests.conftest import EXTRA

    manifest = build_registry(EXTRA).modules["materials"].manifest
    assert list(manifest.events_published) == [CREATED, UPDATED, LINE_CHANGED]
