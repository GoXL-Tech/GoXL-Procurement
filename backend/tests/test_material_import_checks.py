"""Material Master, Phase 5: what the bulk upload's check must catch before anybody confirms.

A row that cannot be stored is an invalid row of the report, with its own line number and
reason. It must never crash the check, and never stop the good rows at confirmation. An
upload is decided once, also when two people decide at the same moment.
"""

from __future__ import annotations

import io
import threading
import time
import uuid
import zipfile
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import text

from app.core.db import tenant_session
from app.core.principal import OrgKind, Principal
from app.core.registry_state import get_registry
from app.main import wire_project_directory
from app.modules.materials import imports, public, service, sheets
from tests.access_harness import Acx, Buyer
from tests.conftest import Org
from tests.test_material_imports import API, CAPABILITY, csv_bytes, item, upload, xlsx_bytes

ITEMS = "item_code,description,uom"
RATES = "item_code,tender_rate_paise,capex_rate_paise,benchmark_rate_paise,approved_qty"
BIGINT = 2**63 - 1  # material_project_lines.*_rate_paise


@pytest.fixture
def buyer(acx: Acx) -> Buyer:
    b = acx.buyer()
    acx.world.entitle(Org(b.org_id, OrgKind.BUYER), CAPABILITY)
    return b


@pytest.fixture
def project_id() -> Iterator[uuid.UUID]:
    known = uuid.uuid4()
    public.register_project_directory(lambda db, org_id, project: project == known)
    yield known
    wire_project_directory(get_registry())


def rates(acx: Acx, b: Buyer, project_id: uuid.UUID, *rows: str) -> dict[str, Any]:
    r = upload(acx, b, csv_bytes(RATES, *rows), kind="project_lines", project_id=project_id)
    assert r.status_code == 201, r.text
    return dict(r.json())


def problems(body: dict[str, Any]) -> dict[int, str]:
    return {e["row"]: e["problem"] for e in body["errors"]}


def confirm(acx: Acx, b: Buyer, body: dict[str, Any]) -> Any:
    return acx.client.post(f"{API}/imports/{body['id']}/confirm", headers=b.admin)


def lines(acx: Acx, b: Buyer, project_id: uuid.UUID) -> dict[str, Any]:
    r = acx.client.get(f"{API}/projects/{project_id}/items", headers=b.admin)
    return {line["item_code"]: line for line in r.json()}


# -- item codes ----------------------------------------------------------------------------


def test_a_code_over_40_characters_is_an_invalid_row(acx: Acx, buyer: Buyer) -> None:
    fits, too_long = "F" * 40, "T" * 41
    body = upload(acx, buyer, csv_bytes(ITEMS, f"{fits},Fits,MT", f"{too_long},Long,MT")).json()
    assert problems(body) == {3: "item_code is longer than 40 characters"}
    assert confirm(acx, buyer, body).status_code == 200
    listed = acx.client.get(f"{API}/items", headers=buyer.admin).json()
    assert [i["item_code"] for i in listed["items"]] == [fits]


def test_codes_are_compared_as_they_are_stored(acx: Acx, buyer: Buyer) -> None:
    """The catalogue keeps one space between words, so these are the same code."""
    item(acx, buyer, "OLD 1")
    body = upload(
        acx, buyer, csv_bytes(ITEMS, "OLD  1,Stored,MT", "NEW 1,First,MT", "NEW  1,Again,MT")
    ).json()
    found = problems(body)
    assert "already in the catalogue" in found[2] and "appears twice" in found[4]
    assert confirm(acx, buyer, body).status_code == 200


# -- numbers -------------------------------------------------------------------------------


def test_rates_are_limited_to_what_the_column_holds(
    acx: Acx, buyer: Buyer, project_id: uuid.UUID
) -> None:
    for code in ("MAX", "OVER", "HUGE"):
        item(acx, buyer, code)
    body = rates(
        acx, buyer, project_id, f"MAX,{BIGINT},,,", f"OVER,,{BIGINT + 1},,", f"HUGE,,,{'9' * 60},"
    )
    found = problems(body)
    assert found[3].startswith("capex_rate_paise is too large")
    assert found[4].startswith("benchmark_rate_paise is too large")
    assert confirm(acx, buyer, body).status_code == 200
    stored = lines(acx, buyer, project_id)
    assert list(stored) == ["MAX"] and stored["MAX"]["tender_rate_paise"] == BIGINT


def test_quantities_are_limited_to_what_the_column_holds(
    acx: Acx, buyer: Buyer, project_id: uuid.UUID
) -> None:
    for code in ("MAX", "OVER", "POWER"):
        item(acx, buyer, code)
    top = "99999999999999.9999"  # numeric(18, 4)
    body = rates(acx, buyer, project_id, f"MAX,,,,{top}", f"OVER,,,,1{'0' * 14}", "POWER,,,,1e400")
    found = problems(body)
    assert set(found) == {3, 4} and all("too large" in why for why in found.values())
    assert confirm(acx, buyer, body).status_code == 200
    assert lines(acx, buyer, project_id)["MAX"]["approved_qty"] == top


def test_a_quantity_excel_wrote_with_a_power_is_reported_as_it_is_stored(
    acx: Acx, buyer: Buyer, project_id: uuid.UUID
) -> None:
    item(acx, buyer, "TINY")
    body = rates(acx, buyer, project_id, "TINY,,,,1E-4")
    assert body["accepted_rows"][0]["approved_qty"] == "0.0001"
    assert confirm(acx, buyer, body).status_code == 200
    assert lines(acx, buyer, project_id)["TINY"]["approved_qty"] == "0.0001"


@pytest.mark.parametrize("value", ["NaN", "nan", "sNaN", "Infinity", "-Infinity", "inf"])
def test_not_a_number_is_one_invalid_row(
    acx: Acx, buyer: Buyer, project_id: uuid.UUID, value: str
) -> None:
    item(acx, buyer, "GOOD")
    item(acx, buyer, "BAD")
    body = rates(acx, buyer, project_id, f"BAD,1,,,{value}", "GOOD,100,,,2.5")
    assert problems(body) == {2: "approved_qty must be a number"}
    assert confirm(acx, buyer, body).status_code == 200
    assert list(lines(acx, buyer, project_id)) == ["GOOD"]


def test_the_same_limits_hold_when_a_line_is_set_by_hand(
    acx: Acx, buyer: Buyer, project_id: uuid.UUID
) -> None:
    where = f"{API}/projects/{project_id}/items/{item(acx, buyer, 'HAND')['id']}"
    for refused in (
        {"tender_rate_paise": BIGINT + 1},
        {"approved_qty": "NaN"},
        {"approved_qty": "1" + "0" * 14},
    ):
        assert acx.client.put(where, json=refused, headers=buyer.admin).status_code == 422
    kept = acx.client.put(where, json={"tender_rate_paise": BIGINT}, headers=buyer.admin)
    assert kept.status_code == 200


# -- row numbers ---------------------------------------------------------------------------


def test_blank_csv_lines_keep_their_place_in_the_count(acx: Acx, buyer: Buyer) -> None:
    body = upload(
        acx, buyer, csv_bytes(ITEMS, "", ",No code,MT", " , ,", "", "A-1,Fine,MT", ",No code,MT")
    ).json()
    assert list(problems(body)) == [3, 7]
    assert body["rows_total"] == 3  # blank lines are not rows


def test_a_cell_of_two_lines_is_one_row(acx: Acx, buyer: Buyer) -> None:
    """Excel numbers rows, not lines of text."""
    body = upload(acx, buyer, csv_bytes(ITEMS, 'A-1,"two', 'lines",MT', ",No code,MT")).json()
    assert list(problems(body)) == [3]


def test_excel_rows_have_the_number_excel_shows(acx: Acx, buyer: Buyer) -> None:
    head = ["item_code", "description", "uom"]
    padded = xlsx_bytes([head, ["", "", ""], ["", "No code", "MT"], [], ["", "No code", "MT"]])
    assert list(problems(upload(acx, buyer, padded, name="a.xlsx").json())) == [3, 5]


def sheet(*rows: str) -> bytes:
    """A workbook written by hand, for rows that are missing from the file altogether."""
    whole = xlsx_bytes([["@"]])
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(whole)) as old, zipfile.ZipFile(out, "w") as new:
        for name in old.namelist():
            body = old.read(name)
            if name.endswith("sheet1.xml"):
                start, end = body.index(b"<sheetData>") + 11, body.index(b"</sheetData>")
                body = body[:start] + "".join(rows).encode() + body[end:]
            new.writestr(name, body)
    return out.getvalue()


def row(attributes: str, *values: str) -> str:
    cells = "".join(
        f'<c r="{chr(65 + i)}1" t="inlineStr"><is><t>{v}</t></is></c>' for i, v in enumerate(values)
    )
    return f"<row{attributes}>{cells}</row>"


def test_excel_rows_left_out_of_the_file_are_counted() -> None:
    """Excel does not write a row nobody touched, and the titles may start lower down."""
    data = sheet(row(' r="3"', "a", "b"), row(' r="6"', "1", "2"), row(' r="9"', "3", "4"))
    assert sheets.read_table(data) == [(6, {"a": "1", "b": "2"}), (9, {"a": "3", "b": "4"})]


def test_excel_rows_without_a_usable_number_are_counted_in_order() -> None:
    data = sheet(row("", "a"), row(' r="x"', "1"), row(' r="-4"', "2"), row(' r="8"', "3"))
    assert [number for number, _ in sheets.read_table(data)] == [2, 3, 8]


# -- files that used to crash the check ------------------------------------------------------


def test_old_line_endings_are_read(acx: Acx, buyer: Buyer) -> None:
    r = upload(acx, buyer, f"{ITEMS}\rA-1,Fine,MT\r,No code,MT\r".encode())
    assert r.status_code == 201, r.text
    assert r.json()["rows_accepted"] == 1 and list(problems(r.json())) == [3]


@pytest.mark.parametrize(
    "data",
    [f"{ITEMS}\nA-1,{'x' * 140_000},MT".encode(), f"{ITEMS}\nA\x00B,Fine,MT".encode()],
    ids=["a giant cell", "a NUL character"],
)
def test_a_damaged_csv_is_refused_not_crashed_on(acx: Acx, buyer: Buyer, data: bytes) -> None:
    r = upload(acx, buyer, data)
    assert r.status_code == 422, r.text
    assert acx.client.get(f"{API}/imports", headers=buyer.admin).json() == []


def test_a_damaged_workbook_is_refused_not_crashed_on(acx: Acx, buyer: Buyer) -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/worksheets/sheet1.xml", "<worksheet>" + "<row/>" * 500)
    data = bytearray(out.getvalue())
    data[60:75] = b"\xff" * 15  # inside the packed worksheet
    assert upload(acx, buyer, bytes(data), name="x.xlsx").status_code == 422


def test_a_file_over_5_mb_is_refused(acx: Acx, buyer: Buyer) -> None:
    line = "A-1,Fine,MT\n"
    limit = imports.MAX_FILE_MB * 1024 * 1024
    padding = b"\n" * (limit - len(ITEMS) - 1 - len(line))
    fits = f"{ITEMS}\n{line}".encode()
    assert len(fits + padding) == limit
    too_big = upload(acx, buyer, fits + padding + b"\n")
    assert too_big.status_code == 422 and "larger than 5 MB" in too_big.text
    purpose = get_registry().document_purpose(imports.MODULE, imports.PURPOSE)
    assert purpose is not None and purpose.max_mb == imports.MAX_FILE_MB


# -- decided once, whoever comes first ---------------------------------------------------------


@pytest.mark.parametrize("second", ["confirm", "cancel"])
def test_two_decisions_at_the_same_moment(
    acx: Acx, buyer: Buyer, project_id: uuid.UUID, second: str
) -> None:
    item(acx, buyer, "ONE")
    import_id = uuid.UUID(rates(acx, buyer, project_id, "ONE,100,,,")["id"])
    actor = Principal(user_id=buyer.admin_id, org_id=buyer.org_id, org_kind=OrgKind.BUYER)
    outcome: list[str] = []

    def decide() -> None:
        try:
            with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER) as db:
                getattr(imports, second)(db, actor, import_id)
            outcome.append("done")
        except service.InvalidMaterial as exc:
            outcome.append(str(exc))

    late = threading.Thread(target=decide)
    with tenant_session(org_id=buyer.org_id, org_kind=OrgKind.BUYER) as db:
        db.execute(text("SELECT 1"))
        imports.confirm(db, actor, import_id)
        late.start()
        time.sleep(0.5)  # the second one is now at the upload the first has not finished
    late.join(10)
    assert outcome == ["this import was already applied"]
    found = acx.client.get(f"{API}/imports/{import_id}", headers=buyer.admin).json()
    assert found["status"] == "applied"
    done = [a for a, _ in acx.audit(buyer.org_id) if a == "materials.import_applied"]
    assert len(done) == 1


# -- the contract about money stays as it was ----------------------------------------------------


def test_rates_stay_whole_paise_and_blank_clears(
    acx: Acx, buyer: Buyer, project_id: uuid.UUID
) -> None:
    item(acx, buyer, "PAY")
    item(acx, buyer, "RUPEE")
    first = rates(acx, buyer, project_id, '"PAY","72,00,050",500,0,3', "RUPEE,72000.50,,,")
    assert "whole number of paise" in problems(first)[3]
    assert confirm(acx, buyer, first).status_code == 200
    assert lines(acx, buyer, project_id)["PAY"]["tender_rate_paise"] == 7200050
    short = upload(
        acx,
        buyer,
        csv_bytes("item_code,capex_rate_paise", "PAY,600"),
        kind="project_lines",
        project_id=project_id,
    ).json()
    assert confirm(acx, buyer, short).status_code == 200
    after = lines(acx, buyer, project_id)["PAY"]
    assert (after["tender_rate_paise"], after["capex_rate_paise"]) == (None, 600)
    assert (after["benchmark_rate_paise"], after["approved_qty"]) == (None, None)
