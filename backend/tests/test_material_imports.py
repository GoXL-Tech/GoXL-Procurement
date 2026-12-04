"""Material Master, Phase 3: bulk upload, the quantity ledger and price history.

The upload is always two steps — check, then confirm or cancel — and nothing reaches the
catalogue until a person confirms. The ledger and the price history are read models filled
by other modules; nothing fills them yet, so the tests use made-up event ids to prove the
counting, the once-per-event rule and the company isolation before any real event arrives.
"""

from __future__ import annotations

import io
import uuid
import zipfile
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.core.db import tenant_session
from app.core.principal import OrgKind, Principal
from app.core.registry_state import get_registry
from app.main import wire_project_directory
from app.modules.materials import ledger, public, service
from tests.access_harness import Acx, Buyer
from tests.conftest import Org

API = "/api/v1/materials"
CAPABILITY = "materials.catalogue"
PRICES = "materials.price_history"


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
    # Put back whatever the application wires, instead of leaving the port empty for
    # every later test in the session: the projects module now answers it for real.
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


def upload(acx: Acx, b: Buyer, data: bytes, *, name: str = "materials.csv", **form: Any) -> Any:
    return acx.client.post(
        f"{API}/imports",
        files={"file": (name, data, "text/csv")},
        data={"kind": form.pop("kind", "items"), **{k: str(v) for k, v in form.items()}},
        headers=b.admin,
    )


def item(acx: Acx, b: Buyer, code: str, **extra: Any) -> dict[str, Any]:
    body = {"item_code": code, "description": extra.pop("description", "Material"), "uom": "MT"}
    body.update(extra)
    r = acx.client.post(f"{API}/items", json=body, headers=b.admin)
    assert r.status_code == 201, r.text
    return dict(r.json())


# -- step 1: check the sheet -------------------------------------------------------------


def test_a_good_csv_is_checked_but_not_applied(acx: Acx, buyer: Buyer) -> None:
    r = upload(
        acx,
        buyer,
        csv_bytes(
            "item_code,description,uom,hsn_code,approved_brands",
            "STL-100,TMT bar 12 mm,MT,7308,Tata;JSW",
            "CEM-100,OPC 53 grade,Bag,2523,UltraTech",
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
    data = xlsx_bytes([["item_code", "description", "uom"], ["XL-1", "From Excel", "Nos"]])
    r = upload(acx, buyer, data, name="materials.xlsx")
    assert r.status_code == 201, r.text
    assert r.json()["rows_accepted"] == 1
    confirmed = acx.client.post(f"{API}/imports/{r.json()['id']}/confirm", headers=buyer.admin)
    assert confirmed.status_code == 200
    listed = acx.client.get(f"{API}/items", headers=buyer.admin).json()
    assert [i["item_code"] for i in listed["items"]] == ["XL-1"]


def test_each_bad_row_is_reported_with_its_line_number(acx: Acx, buyer: Buyer) -> None:
    item(acx, buyer, "DUP-1")
    r = upload(
        acx,
        buyer,
        csv_bytes(
            "item_code,description,uom,hsn_code,category_code",
            "OK-1,Fine,MT,,",
            ",No code,MT,,",
            "BAD-2,,MT,,",
            "BAD-3,No unit,,,",
            "BAD-4,Bad hsn,MT,73O8,",
            "BAD-5,Unknown category,MT,,NOPE",
            "DUP-1,Already in the catalogue,MT,,",
            "TWICE,First,MT,,",
            "TWICE,Second,MT,,",
        ),
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["rows_total"] == 9
    assert body["rows_accepted"] == 2  # OK-1 and the first TWICE
    assert body["rows_rejected"] == 7
    problems = {e["row"]: e["problem"] for e in body["errors"]}
    assert "item_code is required" in problems[3]
    assert "description is required" in problems[4]
    assert "uom is required" in problems[5]
    assert "digits" in problems[6]
    assert "unknown category code NOPE" in problems[7]
    assert "already in the catalogue" in problems[8]
    assert "appears twice" in problems[10]


def test_a_sheet_without_the_needed_columns_is_refused(acx: Acx, buyer: Buyer) -> None:
    r = upload(acx, buyer, csv_bytes("name,price", "Steel,100"))
    assert r.status_code == 422
    assert "item_code" in r.text


def test_an_unreadable_file_is_refused(acx: Acx, buyer: Buyer) -> None:
    assert upload(acx, buyer, b"").status_code == 422
    assert upload(acx, buyer, csv_bytes("item_code,description,uom")).status_code == 422
    assert upload(acx, buyer, b"PK\x03\x04 not really a workbook").status_code == 422


def test_a_workbook_with_xml_declarations_is_refused(acx: Acx, buyer: Buyer) -> None:
    """A spreadsheet never needs a document type declaration; one is a danger sign."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "a">]><worksheet/>',
        )
    r = upload(acx, buyer, out.getvalue(), name="hostile.xlsx")
    assert r.status_code == 422 and "not allowed" in r.text


def test_the_columns_a_sheet_may_contain_are_published(acx: Acx, buyer: Buyer) -> None:
    body = acx.client.get(f"{API}/imports/columns", headers=buyer.admin).json()
    assert "item_code" in body["items"] and "description" in body["items"]
    assert "tender_rate_paise" in body["project_lines"]


# -- step 2: confirm or cancel ------------------------------------------------------------


def test_confirming_applies_only_the_rows_that_passed(acx: Acx, buyer: Buyer) -> None:
    r = upload(
        acx,
        buyer,
        csv_bytes(
            "item_code,description,uom",
            "GOOD-1,Fine,MT",
            "GOOD-2,Also fine,Nos",
            ",Broken,MT",
        ),
    )
    import_id = r.json()["id"]
    confirmed = acx.client.post(f"{API}/imports/{import_id}/confirm", headers=buyer.admin)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "applied"

    listed = acx.client.get(f"{API}/items", headers=buyer.admin).json()
    assert [i["item_code"] for i in listed["items"]] == ["GOOD-1", "GOOD-2"]
    assert listed["total"] == 2


def test_cancelling_applies_nothing(acx: Acx, buyer: Buyer) -> None:
    r = upload(acx, buyer, csv_bytes("item_code,description,uom", "NOPE-1,Fine,MT"))
    import_id = r.json()["id"]
    cancelled = acx.client.post(f"{API}/imports/{import_id}/cancel", headers=buyer.admin)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert acx.client.get(f"{API}/items", headers=buyer.admin).json()["total"] == 0


def test_an_upload_is_decided_only_once(acx: Acx, buyer: Buyer) -> None:
    r = upload(acx, buyer, csv_bytes("item_code,description,uom", "ONCE-1,Fine,MT"))
    import_id = r.json()["id"]
    assert (
        acx.client.post(f"{API}/imports/{import_id}/confirm", headers=buyer.admin).status_code
        == 200
    )
    again = acx.client.post(f"{API}/imports/{import_id}/confirm", headers=buyer.admin)
    assert again.status_code == 422 and "already applied" in again.text
    cancel = acx.client.post(f"{API}/imports/{import_id}/cancel", headers=buyer.admin)
    assert cancel.status_code == 422
    assert acx.client.get(f"{API}/items", headers=buyer.admin).json()["total"] == 1


def test_uploads_are_listed_and_read_back(acx: Acx, buyer: Buyer) -> None:
    first = upload(acx, buyer, csv_bytes("item_code,description,uom", "L-1,One,MT")).json()
    upload(acx, buyer, csv_bytes("item_code,description,uom", "L-2,Two,MT"))
    listed = acx.client.get(f"{API}/imports", headers=buyer.admin).json()
    assert len(listed) == 2  # newest first
    one = acx.client.get(f"{API}/imports/{first['id']}", headers=buyer.admin)
    assert one.status_code == 200 and one.json()["filename"] == "materials.csv"


@pytest.fixture
def projects_missing() -> Iterator[None]:
    """Nothing answers the project port, as before the projects module existed."""
    public.unregister_project_directory()
    yield
    wire_project_directory(get_registry())


def test_an_import_of_project_rates_needs_the_projects_module(
    acx: Acx, buyer: Buyer, projects_missing: None
) -> None:
    """The project safeguard is not bypassed by the upload path."""
    item(acx, buyer, "RATE-1")
    r = upload(
        acx,
        buyer,
        csv_bytes("item_code,tender_rate_paise", "RATE-1,650000"),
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
            "item_code,tender_rate_paise,capex_rate_paise,approved_qty",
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
    assert lines[0]["approved_qty"] == "120.5000"
    assert lines[0]["source"] == "import"


def test_an_upload_needs_permission_and_a_licence(acx: Acx, buyer: Buyer) -> None:
    _, member = acx.member(buyer)
    r = acx.client.post(
        f"{API}/imports",
        files={"file": ("x.csv", csv_bytes("item_code,description,uom", "A,B,C"), "text/csv")},
        data={"kind": "items"},
        headers=member,
    )
    assert r.status_code == 403

    unlicensed = acx.buyer()
    assert (
        upload(acx, unlicensed, csv_bytes("item_code,description,uom", "A,B,C")).status_code == 404
    )


def test_an_upload_is_written_to_the_history_log(acx: Acx, buyer: Buyer) -> None:
    r = upload(acx, buyer, csv_bytes("item_code,description,uom", "AUD-1,Fine,MT"))
    acx.client.post(f"{API}/imports/{r.json()['id']}/confirm", headers=buyer.admin)
    actions = [a for a, _ in acx.audit(buyer.org_id) if a.startswith("materials.import")]
    assert actions == ["materials.import_checked", "materials.import_applied"]


def test_one_company_cannot_see_another_companys_uploads(acx: Acx, buyer: Buyer) -> None:
    other = acx.buyer()
    acx.world.entitle(Org(other.org_id, OrgKind.BUYER), CAPABILITY)
    mine = upload(acx, buyer, csv_bytes("item_code,description,uom", "MINE-1,Fine,MT")).json()
    assert acx.client.get(f"{API}/imports", headers=other.admin).json() == []
    assert acx.client.get(f"{API}/imports/{mine['id']}", headers=other.admin).status_code == 404
    assert (
        acx.client.post(f"{API}/imports/{mine['id']}/confirm", headers=other.admin).status_code
        == 404
    )


# -- the quantity ledger -----------------------------------------------------------------


def line_on_project(acx: Acx, b: Buyer, project_id: uuid.UUID, code: str) -> tuple[str, uuid.UUID]:
    created = item(acx, b, code)
    acx.client.put(
        f"{API}/projects/{project_id}/items/{created['id']}",
        json={"approved_qty": "100"},
        headers=b.admin,
    )
    with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER, user_id=b.admin_id) as db:
        line_id = service.project_line_id(db, project_id, uuid.UUID(created["id"]))
    return created["id"], line_id


def test_nothing_is_ordered_until_another_module_says_so(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    item_id, _ = line_on_project(acx, buyer, project_id, "LED-1")
    body = acx.client.get(
        f"{API}/projects/{project_id}/items/{item_id}/quantities", headers=buyer.admin
    ).json()
    assert body["totals"] == {
        "ordered": "0",
        "received": "0",
        "cancelled": "0",
        "net_ordered": "0",
        "awaiting_delivery": "0",
    }
    assert body["movements"] == []


def test_movements_are_added_up(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    item_id, line_id = line_on_project(acx, buyer, project_id, "LED-2")
    with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER) as db:
        for kind, qty, event in (
            ("ordered", "60", "po-1"),
            ("ordered", "40", "po-2"),
            ("received", "25.5", "grn-1"),
            ("cancelled", "10", "po-2-cancel"),
        ):
            assert ledger.record_quantity(
                db,
                org_id=buyer.org_id,
                project_line_id=line_id,
                kind=kind,
                qty=qty,
                source_module="test_orders",
                source_event_id=event,
            )
    body = acx.client.get(
        f"{API}/projects/{project_id}/items/{item_id}/quantities", headers=buyer.admin
    ).json()
    assert body["totals"]["ordered"] == "100.0000"
    assert body["totals"]["received"] == "25.5000"
    assert body["totals"]["cancelled"] == "10.0000"
    assert body["totals"]["net_ordered"] == "90.0000"
    assert body["totals"]["awaiting_delivery"] == "64.5000"
    assert len(body["movements"]) == 4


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
            kind="ordered",
            qty="10",
            source_module="test_orders",
            source_event_id="po-same",
        )
        second = ledger.record_quantity(
            db,
            org_id=buyer.org_id,
            project_line_id=line_id,
            kind="ordered",
            qty="10",
            source_module="test_orders",
            source_event_id="po-same",
        )
    assert first is True and second is False
    body = acx.client.get(
        f"{API}/projects/{project_id}/items/{item_id}/quantities", headers=buyer.admin
    ).json()
    assert body["totals"]["ordered"] == "10.0000"


def test_a_bad_movement_is_refused(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    _, line_id = line_on_project(acx, buyer, project_id, "LED-4")
    with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER) as db:
        for bad in (
            {"kind": "invented", "qty": "1"},
            {"kind": "ordered", "qty": "0"},
            {"kind": "ordered", "qty": "-5"},
            {"kind": "ordered", "qty": "1.000005"},
            {"kind": "ordered", "qty": "lots"},
        ):
            with pytest.raises(ledger.InvalidMovement):
                ledger.record_quantity(
                    db,
                    org_id=buyer.org_id,
                    project_line_id=line_id,
                    source_module="test_orders",
                    source_event_id=uuid.uuid4().hex,
                    **bad,  # type: ignore[arg-type]
                )


def test_quantities_need_the_project_check(acx: Acx, buyer: Buyer, projects_missing: None) -> None:
    created = item(acx, buyer, "LED-5")
    r = acx.client.get(
        f"{API}/projects/{uuid.uuid4()}/items/{created['id']}/quantities", headers=buyer.admin
    )
    assert r.status_code == 503


def test_a_material_not_on_the_project_has_no_quantities(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    created = item(acx, buyer, "LED-6")
    r = acx.client.get(
        f"{API}/projects/{project_id}/items/{created['id']}/quantities", headers=buyer.admin
    )
    assert r.status_code == 404


# -- purchase price history --------------------------------------------------------------


def test_price_history_needs_its_own_licence(acx: Acx, buyer: Buyer) -> None:
    created = item(acx, buyer, "PRC-1")
    # The company has the catalogue licence but not the price-history one.
    assert (
        acx.client.get(f"{API}/items/{created['id']}/prices", headers=buyer.admin).status_code
        == 404
    )

    acx.world.entitle(Org(buyer.org_id, OrgKind.BUYER), PRICES)
    r = acx.client.get(f"{API}/items/{created['id']}/prices", headers=buyer.admin)
    assert r.status_code == 200
    assert r.json() == {
        "purchases": [],
        "count": 0,
        "last_rate_paise": None,
        "lowest_rate_paise": None,
        "highest_rate_paise": None,
        "average_rate_paise": None,
    }


def test_prices_are_recorded_and_read_back(acx: Acx, buyer: Buyer) -> None:
    acx.world.entitle(Org(buyer.org_id, OrgKind.BUYER), PRICES)
    created = item(acx, buyer, "PRC-2")
    item_id = uuid.UUID(created["id"])
    with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER) as db:
        for rate, event in ((6_000_000, "po-a"), (6_400_000, "po-b"), (6_200_000, "po-c")):
            assert ledger.record_price(
                db,
                org_id=buyer.org_id,
                item_id=item_id,
                unit_rate_paise=rate,
                source_module="test_orders",
                source_event_id=event,
                po_ref=f"PO-{event}",
            )
        repeat = ledger.record_price(
            db,
            org_id=buyer.org_id,
            item_id=item_id,
            unit_rate_paise=9_999,
            source_module="test_orders",
            source_event_id="po-a",
        )
    assert repeat is False  # the same order is not recorded twice

    body = acx.client.get(f"{API}/items/{created['id']}/prices", headers=buyer.admin).json()
    assert body["count"] == 3
    assert body["lowest_rate_paise"] == 6_000_000
    assert body["highest_rate_paise"] == 6_400_000
    assert body["average_rate_paise"] == 6_200_000
    assert all(p["po_ref"].startswith("PO-") for p in body["purchases"])


def test_a_bad_price_is_refused(acx: Acx, buyer: Buyer) -> None:
    created = item(acx, buyer, "PRC-3")
    with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER) as db:
        for bad in ({"unit_rate_paise": -1}, {"unit_rate_paise": True}):
            with pytest.raises(ledger.InvalidMovement):
                ledger.record_price(
                    db,
                    org_id=buyer.org_id,
                    item_id=uuid.UUID(created["id"]),
                    source_module="test_orders",
                    source_event_id=uuid.uuid4().hex,
                    **bad,  # type: ignore[arg-type]
                )
        with pytest.raises(ledger.InvalidMovement):
            ledger.record_price(
                db,
                org_id=buyer.org_id,
                item_id=uuid.UUID(created["id"]),
                unit_rate_paise=100,
                source_module="",
                source_event_id="x",
            )


def test_one_company_never_sees_another_companys_prices(acx: Acx, buyer: Buyer) -> None:
    other = acx.buyer()
    for org in (buyer, other):
        acx.world.entitle(Org(org.org_id, OrgKind.BUYER), CAPABILITY)
        acx.world.entitle(Org(org.org_id, OrgKind.BUYER), PRICES)
    mine = item(acx, buyer, "PRC-4")
    with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER) as db:
        ledger.record_price(
            db,
            org_id=buyer.org_id,
            item_id=uuid.UUID(mine["id"]),
            unit_rate_paise=1_000,
            source_module="test_orders",
            source_event_id="po-mine",
        )
    assert (
        acx.client.get(f"{API}/items/{mine['id']}/prices", headers=other.admin).status_code == 404
    )


def test_no_remaining_budget_figure_is_offered(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    """BRG-M6 is still open, so no such number is worked out anywhere."""
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    item_id, _ = line_on_project(acx, buyer, project_id, "BUD-1")
    lines = acx.client.get(f"{API}/projects/{project_id}/items", headers=buyer.admin).json()
    quantities = acx.client.get(
        f"{API}/projects/{project_id}/items/{item_id}/quantities", headers=buyer.admin
    ).json()
    for body in (lines[0], quantities, quantities["totals"]):
        assert not any("budget" in key or "remaining" in key for key in body)


def test_the_public_reads_are_available_to_a_module(
    acx: Acx, buyer: Buyer, projects_available: list[uuid.UUID]
) -> None:
    project_id = uuid.uuid4()
    projects_available.append(project_id)
    item_id, line_id = line_on_project(acx, buyer, project_id, "PUB-1")
    with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER, user_id=buyer.admin_id) as db:
        assert public.get_item(db, uuid.UUID(item_id))["item_code"] == "PUB-1"
        assert len(public.project_items(db, actor(buyer), project_id)) == 1
        assert public.quantities(db, line_id)["ordered"] == "0"
