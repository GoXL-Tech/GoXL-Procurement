"""Service Master, Phase 2: bulk import and the awarded-quantity ledger.

The import is always two steps - check, then confirm or cancel - and nothing reaches the
catalogue until a person confirms. The ledger is a read model filled by other modules;
nothing fills it yet, so the tests use made-up event ids to prove the counting, the
once-per-event rule and the company isolation before any real award arrives.
"""

from __future__ import annotations

import io
import uuid
import zipfile
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind, Principal
from app.core.registry_state import get_registry
from app.main import build_registry, wire_project_directory
from app.modules.services import ledger, public
from tests.access_harness import Acx, Buyer
from tests.conftest import EXTRA, Org

API = "/api/v1/services"
CAPABILITY = "services.catalogue"
NEW_TABLES = ("service_imports", "service_quantity_ledger")


@pytest.fixture
def buyer(acx: Acx) -> Buyer:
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
    wire_project_directory(get_registry())


@pytest.fixture
def projects_missing() -> Iterator[None]:
    """Nothing answers the project port, as before the projects module existed."""
    public.unregister_project_directory()
    yield
    wire_project_directory(get_registry())


def actor(b: Buyer) -> Principal:
    return Principal(user_id=b.admin_id, org_id=b.org_id, org_kind=OrgKind.BUYER)


def csv_bytes(*lines: str) -> bytes:
    return "\n".join(lines).encode("utf-8")


def xlsx_bytes(rows: list[list[str]]) -> bytes:
    """A minimal real .xlsx file: a zip holding one worksheet with inline strings."""
    cells = []
    for r, row in enumerate(rows, start=1):
        body = "".join(
            f'<c r="{chr(64 + c)}{r}" t="inlineStr"><is><t>{value}</t></is></c>'
            for c, value in enumerate(row, start=1)
        )
        cells.append(f'<row r="{r}">{body}</row>')
    sheet = (
        '<?xml version="1.0"?><worksheet'
        ' xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{''.join(cells)}</sheetData></worksheet>"
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types/>')
        archive.writestr("xl/worksheets/sheet1.xml", sheet)
    return out.getvalue()


def upload(acx: Acx, b: Buyer, data: bytes, *, name: str = "services.csv", **form: Any) -> Any:
    return acx.client.post(
        f"{API}/imports",
        files={"file": (name, data, "text/csv")},
        data={"kind": form.pop("kind", "items"), **{k: str(v) for k, v in form.items()}},
        headers=b.admin,
    )


def item(acx: Acx, b: Buyer, code: str, **extra: Any) -> dict[str, Any]:
    body = {
        "service_code": code,
        "title": extra.pop("title", "Shuttering work"),
        "unit": extra.pop("unit", "sqm"),
    }
    body.update(extra)
    r = acx.client.post(f"{API}/items", json=body, headers=b.admin)
    assert r.status_code == 201, r.text
    return dict(r.json())


# -- the new tables ----------------------------------------------------------------------


def test_the_manifest_owns_the_new_tables() -> None:
    manifest = build_registry(EXTRA).modules["services"].manifest
    assert set(NEW_TABLES) <= set(manifest.owns_tables)
    assert [p.id for p in manifest.document_purposes] == ["service_import"]


def test_the_new_tables_have_forced_row_level_security(world: Any) -> None:
    with owner_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class"
                " WHERE relname = ANY(:t)"
            ),
            {"t": list(NEW_TABLES)},
        ).all()
    assert len(rows) == 2
    assert all(r.relrowsecurity and r.relforcerowsecurity for r in rows)


def test_the_ledger_is_append_only_for_the_application(acx: Acx, buyer: Buyer) -> None:
    """A past fact is never rewritten or deleted: the application may only insert and read."""
    for statement in (
        "DELETE FROM service_quantity_ledger",
        "UPDATE service_quantity_ledger SET qty = 1",
        "DELETE FROM service_imports",
    ):
        with pytest.raises(ProgrammingError, match="permission denied"):
            with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER) as db:
                db.execute(text(statement))


# -- step 1: check the sheet -------------------------------------------------------------


def test_a_good_csv_is_checked_but_not_applied(acx: Acx, buyer: Buyer) -> None:
    r = upload(
        acx,
        buyer,
        csv_bytes(
            "service_code,title,unit,scope_of_work,sac_code",
            "SRV-100,Shuttering and de-shuttering,sqm,As per drawing,995454",
            "SRV-101,Plastering 12 mm,sqm,Internal walls,995459",
        ),
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "checked"
    assert (body["rows_total"], body["rows_accepted"], body["rows_rejected"]) == (2, 2, 0)
    assert body["errors"] == []
    assert body["document_id"] is not None  # a copy of the sheet was kept

    # Nothing is in the catalogue yet.
    assert acx.client.get(f"{API}/items", headers=buyer.admin).json()["total"] == 0


def test_an_excel_sheet_is_read_too(acx: Acx, buyer: Buyer) -> None:
    data = xlsx_bytes(
        [["service_code", "title", "unit"], ["XLS-1", "Excavation in hard rock", "cum"]]
    )
    r = upload(acx, buyer, data, name="services.xlsx")
    assert r.status_code == 201, r.text
    assert r.json()["rows_accepted"] == 1


def test_each_bad_row_is_reported_with_its_line_number(acx: Acx, buyer: Buyer) -> None:
    item(acx, buyer, "SRV-DUP")
    r = upload(
        acx,
        buyer,
        csv_bytes(
            "service_code,title,unit,category_code,sac_code",
            ",No code,sqm,,",  # line 2: no service code, and none is generated
            "SRV-DUP,Already there,sqm,,",  # line 3: already in the catalogue
            "SRV-200,Fine,sqm,NOPE,",  # line 4: unknown category
            "SRV-201,Fine,sqm,,99A454",  # line 5: a SAC code that is not digits
            "SRV-202,,sqm,,",  # line 6: no title
            "SRV-203,Fine,sqm,,995454",  # line 7: good
            "SRV-203,Twice,sqm,,",  # line 8: the same code twice in one sheet
        ),
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert (body["rows_total"], body["rows_accepted"], body["rows_rejected"]) == (7, 1, 6)
    assert [e["row"] for e in body["errors"]] == [2, 3, 4, 5, 6, 8]
    problems = " ".join(e["problem"] for e in body["errors"])
    assert "never generated" in problems
    assert "already in the catalogue" in problems
    assert "unknown category code NOPE" in problems
    assert "digits only" in problems
    assert "appears twice" in problems


def test_a_sheet_without_the_needed_columns_is_refused(acx: Acx, buyer: Buyer) -> None:
    r = upload(acx, buyer, csv_bytes("title,unit", "No code,sqm"))
    assert r.status_code == 422 and "service_code" in r.text


def test_an_unreadable_file_is_refused(acx: Acx, buyer: Buyer) -> None:
    r = upload(acx, buyer, b"PK\x03\x04 not really a workbook", name="services.xlsx")
    assert r.status_code == 422 and "not a readable Excel workbook" in r.text
    assert upload(acx, buyer, b"").status_code == 422


def test_a_workbook_with_xml_declarations_is_refused(acx: Acx, buyer: Buyer) -> None:
    """A spreadsheet never needs a DOCTYPE, and that is how XML attacks its reader."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types/>')
        archive.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a SYSTEM "file:///etc/passwd">]>'
            "<worksheet/>",
        )
    r = upload(acx, buyer, out.getvalue(), name="bad.xlsx")
    assert r.status_code == 422 and "not allowed" in r.text


def test_the_columns_a_sheet_may_contain_are_published(acx: Acx, buyer: Buyer) -> None:
    body = acx.client.get(f"{API}/imports/columns", headers=buyer.admin).json()
    assert body["items"][0] == "service_code"
    assert "scope_of_work" in body["items"] and "sac_code" in body["items"]
    assert "hsn_code" not in body["items"]  # a service is not a product
    assert body["project_lines"] == [
        "service_code",
        "tender_rate_paise",
        "capex_rate_paise",
        "approved_qty",
    ]


# -- step 2: confirm or cancel ------------------------------------------------------------


def test_confirming_applies_only_the_rows_that_passed(acx: Acx, buyer: Buyer) -> None:
    checked = upload(
        acx,
        buyer,
        csv_bytes(
            "service_code,title,unit,sac_code",
            "OK-1,Good one,sqm,995454",
            ",Bad one,sqm,",
        ),
    ).json()
    r = acx.client.post(f"{API}/imports/{checked['id']}/confirm", headers=buyer.admin)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "applied"
    assert r.json()["accepted_rows"] == []  # the kept rows are cleared once applied

    listed = acx.client.get(f"{API}/items", headers=buyer.admin).json()
    assert [i["service_code"] for i in listed["items"]] == ["OK-1"]
    assert listed["items"][0]["sac_code"] == "995454"


def test_an_import_publishes_the_same_events_a_manual_change_would(acx: Acx, buyer: Buyer) -> None:
    checked = upload(
        acx, buyer, csv_bytes("service_code,title,unit", "EVT-1,From a sheet,sqm")
    ).json()
    acx.client.post(f"{API}/imports/{checked['id']}/confirm", headers=buyer.admin)
    with owner_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT event_type, event_version, payload FROM outbox_events"
                " WHERE org_id = :o AND module = 'services' ORDER BY id"
            ),
            {"o": buyer.org_id},
        ).all()
    assert [r.event_type for r in rows] == ["services.item_created"]
    assert rows[0].event_version == 1
    assert rows[0].payload["service_code"] == "EVT-1"
    assert rows[0].payload["source"] == "import"
    assert rows[0].payload["source_ref"] == checked["id"]


def test_a_cancelled_import_publishes_nothing(acx: Acx, buyer: Buyer) -> None:
    checked = upload(
        acx, buyer, csv_bytes("service_code,title,unit", "NONE-1,Not wanted,sqm")
    ).json()
    r = acx.client.post(f"{API}/imports/{checked['id']}/cancel", headers=buyer.admin)
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert acx.client.get(f"{API}/items", headers=buyer.admin).json()["total"] == 0
    with owner_engine().connect() as conn:
        count = conn.execute(
            text("SELECT count(*) FROM outbox_events WHERE org_id = :o AND module = 'services'"),
            {"o": buyer.org_id},
        ).scalar_one()
    assert count == 0


def test_an_import_is_decided_only_once(acx: Acx, buyer: Buyer) -> None:
    checked = upload(acx, buyer, csv_bytes("service_code,title,unit", "ONE-1,Once,sqm")).json()
    assert (
        acx.client.post(f"{API}/imports/{checked['id']}/confirm", headers=buyer.admin).status_code
        == 200
    )
    again = acx.client.post(f"{API}/imports/{checked['id']}/confirm", headers=buyer.admin)
    assert again.status_code == 422 and "already applied" in again.text
    assert (
        acx.client.post(f"{API}/imports/{checked['id']}/cancel", headers=buyer.admin).status_code
        == 422
    )


def test_a_failed_row_rolls_the_whole_confirmation_back(acx: Acx, buyer: Buyer) -> None:
    """If applying one row fails, the import applies nothing and stays undecided."""
    checked = upload(
        acx,
        buyer,
        csv_bytes("service_code,title,unit", "ROLL-1,First,sqm", "ROLL-2,Second,sqm"),
    ).json()
    # Someone adds ROLL-2 by hand in between, so the second row of the import now clashes.
    item(acx, buyer, "ROLL-2", title="Added by hand")
    r = acx.client.post(f"{API}/imports/{checked['id']}/confirm", headers=buyer.admin)
    assert r.status_code == 422 and "already used" in r.text
    codes = [
        i["service_code"]
        for i in acx.client.get(f"{API}/items", headers=buyer.admin).json()["items"]
    ]
    assert codes == ["ROLL-2"]  # ROLL-1 was not applied
    assert (
        acx.client.get(f"{API}/imports/{checked['id']}", headers=buyer.admin).json()["status"]
        == "checked"
    )


def test_imports_are_listed_and_read_back(acx: Acx, buyer: Buyer) -> None:
    first = upload(acx, buyer, csv_bytes("service_code,title,unit", "L-1,One,sqm")).json()
    upload(acx, buyer, csv_bytes("service_code,title,unit", "L-2,Two,sqm"))
    listed = acx.client.get(f"{API}/imports", headers=buyer.admin).json()
    assert len(listed) == 2  # newest first
    one = acx.client.get(f"{API}/imports/{first['id']}", headers=buyer.admin)
    assert one.status_code == 200 and one.json()["filename"] == "services.csv"


# -- project rates through an import -----------------------------------------------------


def test_an_import_of_project_rates_needs_the_projects_module(
    acx: Acx, buyer: Buyer, projects_missing: None
) -> None:
    """The project safeguard is not bypassed by the import path."""
    item(acx, buyer, "RATE-1")
    r = upload(
        acx,
        buyer,
        csv_bytes("service_code,tender_rate_paise", "RATE-1,650000"),
        kind="project_lines",
        project_id=uuid.uuid4(),
    )
    assert r.status_code == 503 and "projects module" in r.text


def test_project_rates_are_imported_once_the_project_can_be_checked(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    created = item(acx, buyer, "RATE-2")
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    r = upload(
        acx,
        buyer,
        csv_bytes(
            "service_code,tender_rate_paise,capex_rate_paise,approved_qty",
            "RATE-2,650000,620000,120.5",
            "GHOST-9,1,1,1",
        ),
        kind="project_lines",
        project_id=project_id,
    )
    assert r.status_code == 201, r.text
    assert r.json()["rows_accepted"] == 1
    assert "not in the catalogue" in r.json()["errors"][0]["problem"]

    confirmed = acx.client.post(f"{API}/imports/{r.json()['id']}/confirm", headers=buyer.admin)
    assert confirmed.status_code == 200
    lines = acx.client.get(f"{API}/projects/{project_id}/items", headers=buyer.admin).json()
    assert len(lines) == 1
    assert lines[0]["item_id"] == created["id"]
    assert lines[0]["tender_rate_paise"] == 650000
    assert lines[0]["capex_rate_paise"] == 620000
    assert lines[0]["approved_qty"] == "120.5000"
    assert lines[0]["source"] == "import"


def test_a_bad_rate_in_a_sheet_is_reported_not_stored(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    item(acx, buyer, "RATE-3")
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    r = upload(
        acx,
        buyer,
        csv_bytes(
            "service_code,tender_rate_paise,approved_qty",
            "RATE-3,not a number,10",
        ),
        kind="project_lines",
        project_id=project_id,
    )
    assert r.status_code == 201
    assert r.json()["rows_accepted"] == 0
    assert "whole number of paise" in r.json()["errors"][0]["problem"]


# -- licence, permission and isolation ---------------------------------------------------


def test_an_import_needs_permission_and_a_licence(acx: Acx, buyer: Buyer) -> None:
    _, member = acx.member(buyer)
    r = acx.client.post(
        f"{API}/imports",
        files={"file": ("x.csv", csv_bytes("service_code,title,unit", "A,B,C"), "text/csv")},
        data={"kind": "items"},
        headers=member,
    )
    assert r.status_code == 403

    unlicensed = acx.buyer()
    assert upload(acx, unlicensed, csv_bytes("service_code,title,unit", "A,B,C")).status_code == 404


def test_an_import_is_written_to_the_history_log(acx: Acx, buyer: Buyer) -> None:
    r = upload(acx, buyer, csv_bytes("service_code,title,unit", "AUD-1,Fine,sqm"))
    acx.client.post(f"{API}/imports/{r.json()['id']}/confirm", headers=buyer.admin)
    actions = [a for a, _ in acx.audit(buyer.org_id) if a.startswith("services.import")]
    assert actions == ["services.import_checked", "services.import_applied"]


def test_one_company_cannot_see_another_companys_imports(acx: Acx, buyer: Buyer) -> None:
    other = acx.buyer()
    acx.world.entitle(Org(other.org_id, OrgKind.BUYER), CAPABILITY)
    mine = upload(acx, buyer, csv_bytes("service_code,title,unit", "MINE-1,Fine,sqm")).json()
    assert acx.client.get(f"{API}/imports", headers=other.admin).json() == []
    assert acx.client.get(f"{API}/imports/{mine['id']}", headers=other.admin).status_code == 404
    assert (
        acx.client.post(f"{API}/imports/{mine['id']}/confirm", headers=other.admin).status_code
        == 404
    )


# -- the awarded-quantity ledger ---------------------------------------------------------


def line_on_project(acx: Acx, b: Buyer, project_id: uuid.UUID, code: str) -> tuple[str, uuid.UUID]:
    created = item(acx, b, code)
    r = acx.client.put(
        f"{API}/projects/{project_id}/items/{created['id']}",
        json={"approved_qty": "100"},
        headers=b.admin,
    )
    assert r.status_code == 200, r.text
    with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER, user_id=b.admin_id) as db:
        line_id = public.project_line_id(db, project_id, uuid.UUID(created["id"]))
    return created["id"], line_id


def test_nothing_is_awarded_until_another_module_says_so(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    item_id, _ = line_on_project(acx, buyer, project_id, "LED-1")
    body = acx.client.get(
        f"{API}/projects/{project_id}/items/{item_id}/quantities", headers=buyer.admin
    ).json()
    assert body["totals"] == {"awarded": "0", "cancelled": "0", "net_awarded": "0"}
    assert body["movements"] == []


def test_movements_are_added_up(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    item_id, line_id = line_on_project(acx, buyer, project_id, "LED-2")
    with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER) as db:
        for kind, qty, event in (
            ("awarded", "60", "so-1"),
            ("awarded", "40.25", "so-2"),
            ("cancelled", "10", "so-2-cancel"),
        ):
            assert ledger.record_quantity(
                db,
                org_id=buyer.org_id,
                project_line_id=line_id,
                kind=kind,
                qty=qty,
                source_module="test_service_orders",
                source_event_id=event,
            )
    body = acx.client.get(
        f"{API}/projects/{project_id}/items/{item_id}/quantities", headers=buyer.admin
    ).json()
    assert body["totals"]["awarded"] == "100.2500"
    assert body["totals"]["cancelled"] == "10.0000"
    assert body["totals"]["net_awarded"] == "90.2500"
    assert len(body["movements"]) == 3
    assert body["movements"][0]["source_module"] == "test_service_orders"


def test_the_same_event_is_counted_once(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    item_id, line_id = line_on_project(acx, buyer, project_id, "LED-3")
    with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER) as db:
        first = ledger.record_quantity(
            db,
            org_id=buyer.org_id,
            project_line_id=line_id,
            kind="awarded",
            qty="10",
            source_module="test_service_orders",
            source_event_id="so-same",
        )
        second = ledger.record_quantity(
            db,
            org_id=buyer.org_id,
            project_line_id=line_id,
            kind="awarded",
            qty="10",
            source_module="test_service_orders",
            source_event_id="so-same",
        )
    assert first is True and second is False
    body = acx.client.get(
        f"{API}/projects/{project_id}/items/{item_id}/quantities", headers=buyer.admin
    ).json()
    assert body["totals"]["awarded"] == "10.0000"


def test_a_bad_movement_is_refused(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    _, line_id = line_on_project(acx, buyer, project_id, "LED-4")
    with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER) as db:
        for bad in (
            {"kind": "received", "qty": "1"},  # services are awarded, not received
            {"kind": "awarded", "qty": "0"},
            {"kind": "awarded", "qty": "-5"},
            {"kind": "awarded", "qty": "1.000005"},
            {"kind": "awarded", "qty": "lots"},
        ):
            with pytest.raises(ledger.InvalidMovement):
                ledger.record_quantity(
                    db,
                    org_id=buyer.org_id,
                    project_line_id=line_id,
                    source_module="test_service_orders",
                    source_event_id=uuid.uuid4().hex,
                    **bad,  # type: ignore[arg-type]
                )


def test_quantities_need_the_project_check(acx: Acx, buyer: Buyer, projects_missing: None) -> None:
    created = item(acx, buyer, "LED-5")
    r = acx.client.get(
        f"{API}/projects/{uuid.uuid4()}/items/{created['id']}/quantities", headers=buyer.admin
    )
    assert r.status_code == 503


def test_a_service_not_on_the_project_has_no_quantities(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    created = item(acx, buyer, "LED-6")
    r = acx.client.get(
        f"{API}/projects/{project_id}/items/{created['id']}/quantities", headers=buyer.admin
    )
    assert r.status_code == 404


def test_one_company_never_sees_another_companys_movements(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    other = acx.buyer()
    acx.world.entitle(Org(other.org_id, OrgKind.BUYER), CAPABILITY)
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    item_id, line_id = line_on_project(acx, buyer, project_id, "ISO-1")
    with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER) as db:
        ledger.record_quantity(
            db,
            org_id=buyer.org_id,
            project_line_id=line_id,
            kind="awarded",
            qty="25",
            source_module="test_service_orders",
            source_event_id="so-mine",
        )
    # The other company reads nothing of it, through the API or straight from the table.
    assert (
        acx.client.get(
            f"{API}/projects/{project_id}/items/{item_id}/quantities", headers=other.admin
        ).status_code
        == 404
    )
    with tenant_session(org_id=other.org_id, org_kind=OrgKind.BUYER) as db:
        assert ledger.quantities(db, line_id)["awarded"] == "0"
        assert ledger.movements(db, line_id) == []


# -- what is deliberately not worked out -------------------------------------------------


def test_no_balance_to_award_figure_is_offered(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    """BRG-M6 and BRG-O1 are still open, so no such number is worked out anywhere."""
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    item_id, _ = line_on_project(acx, buyer, project_id, "BUD-1")
    lines = acx.client.get(f"{API}/projects/{project_id}/items", headers=buyer.admin).json()
    quantities = acx.client.get(
        f"{API}/projects/{project_id}/items/{item_id}/quantities", headers=buyer.admin
    ).json()
    for body in (lines[0], quantities, quantities["totals"]):
        assert not any(
            word in key
            for key in body
            for word in ("budget", "remaining", "balance", "scope_value")
        )


def test_the_public_interface_is_ready_for_service_orders(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    item_id, line_id = line_on_project(acx, buyer, project_id, "PUB-1")
    with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER, user_id=buyer.admin_id) as db:
        assert public.get_item(db, uuid.UUID(item_id))["service_code"] == "PUB-1"
        assert len(public.project_items(db, actor(buyer), project_id)) == 1
        assert public.awarded_quantities(db, line_id)["net_awarded"] == "0"
        assert public.record_awarded_quantity(
            db,
            org_id=buyer.org_id,
            project_line_id=line_id,
            kind="awarded",
            qty="5",
            source_module="service_orders",
            source_event_id="so-public-1",
        )
        assert public.awarded_quantities(db, line_id)["net_awarded"] == "5.0000"
        assert len(public.quantity_movements(db, line_id)) == 1
