"""Party Ledger part 2: bank statements and matching payments with the bank (screen 22)."""

from __future__ import annotations

import io
import zipfile
from datetime import date, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import owner_engine
from app.modules.payables.bank import parse_amount, parse_date
from tests.access_harness import Acx
from tests.test_payables import TODAY, get, paid, post, setup

D = TODAY.strftime("%d/%m/%Y")


def csv_file(*rows: str, header: str = "Date,Narration,Ref No,Debit,Credit") -> bytes:
    return ("\n".join([header, *rows]) + "\n").encode()


def upload(acx: Acx, h: dict[str, str], data: bytes, name: str = "sbi.csv") -> Any:
    return acx.client.post(
        "/api/v1/payables/bank-statements",
        files={"file": (name, data, "text/csv")},
        data={"bank_label": "SBI current a/c"},
        headers=h,
    )


def xlsx(rows: list[list[str]]) -> bytes:
    """A minimal workbook with inline strings (numbers as plain values)."""
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    body = []
    for r, row in enumerate(rows, start=1):
        cells = []
        for c, value in enumerate(row):
            ref = f"{chr(65 + c)}{r}"
            if value.replace(".", "").isdigit():
                cells.append(f'<c r="{ref}"><v>{value}</v></c>')
            else:
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{value}</t></is></c>')
        body.append(f'<row r="{r}">{"".join(cells)}</row>')
    sheet = f'<worksheet xmlns="{ns}"><sheetData>{"".join(body)}</sheetData></worksheet>'
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("xl/workbook.xml", f'<workbook xmlns="{ns}"/>')
        z.writestr("xl/worksheets/sheet1.xml", sheet)
    return out.getvalue()


def test_statement_lines_match_payments_by_utr(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    pay = paid(acx, b, v, accounts, 25_000, utr="SBIN0001").json()
    r = upload(
        acx,
        accounts,
        csv_file(
            f'{D},NEFT-SBIN0001-SHREE STEEL,SBIN0001,"25,000.00",',
            f"{D},Interest credit,,,120.00",  # money in: skipped
            "31/02/2026,Bad date,X1,100.00,",  # reported, never guessed
            f'{D},SALARY DEC,SAL12,"1,50,000.00",',  # not a vendor payment
        ),
    )
    assert r.status_code == 201, r.text
    st = r.json()
    assert (st["rows_read"], st["lines_kept"], st["skipped"], st["matched_now"]) == (4, 2, 1, 1)
    assert st["problems"] == ["line 4: unreadable date '31/02/2026'"]
    assert (st["matched"], st["unmatched"]) == (1, 1)
    p = get(acx, accounts, f"payments/{pay['id']}").json()
    assert (p["bank_match"], p["bank_match_kind"]) == ("matched", "utr")
    s = get(acx, accounts, "summary").json()
    assert (s["payments_matched_with_bank"], s["bank_lines_unmatched"]) == (1, 1)


def test_amount_and_date_match_only_when_there_is_one_answer(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    lone = paid(acx, b, v, accounts, 12_345).json()  # no UTR
    twin1 = paid(acx, b, v, accounts, 9_999).json()
    twin2 = paid(acx, b, v, accounts, 9_999).json()
    two_days = (TODAY + timedelta(days=2)).strftime("%d/%m/%Y")
    r = upload(acx, accounts, csv_file(f"{two_days},IMPS,IMPS777,12345,", f"{D},NEFT,N1,9999,"))
    assert r.json()["matched_now"] == 1
    p = get(acx, accounts, f"payments/{lone['id']}").json()
    assert (p["bank_match_kind"], p["utr"]) == ("amount_date", "IMPS777")  # UTR filled in
    for twin in (twin1, twin2):  # two payments could fit one line: left for a person
        assert get(acx, accounts, f"payments/{twin['id']}").json()["bank_match"] == "unmatched"


def test_matching_by_hand_unmatching_and_ignoring(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    pay = paid(acx, b, v, accounts, 5_000).json()
    st = upload(acx, accounts, csv_file(f"{D},Cheque 123,CHQ123,4999,", f"{D},GST,G1,800,"))
    lines = {x["reference"]: x for x in get(acx, accounts, "bank-lines", status="unmatched").json()}
    chq, gst = lines["CHQ123"]["id"], lines["G1"]["id"]
    # Amounts differ by one rupee: a note is required.
    assert post(acx, accounts, f"bank-lines/{chq}/match", payment_id=pay["id"]).status_code == 422
    r = post(acx, accounts, f"bank-lines/{chq}/match", payment_id=pay["id"], note="bank charge")
    assert r.status_code == 200 and r.json()["match_kind"] == "manual"
    assert post(acx, accounts, f"bank-lines/{gst}/match", payment_id=pay["id"]).status_code == 409
    assert post(acx, accounts, f"bank-lines/{chq}/unmatch", reason="").status_code == 422
    r = post(acx, accounts, f"bank-lines/{chq}/unmatch", reason="wrong payment")
    assert r.status_code == 200 and r.json()["status"] == "unmatched"
    assert get(acx, accounts, f"payments/{pay['id']}").json()["bank_match"] == "unmatched"
    r = post(acx, accounts, f"bank-lines/{gst}/ignore", reason="GST payment, not a vendor")
    assert r.status_code == 200 and r.json()["status"] == "ignored"
    statement = get(acx, accounts, f"bank-statements/{st.json()['id']}").json()
    assert (statement["ignored"], statement["unmatched"], len(statement["lines"])) == (1, 1, 2)


def test_mark_matched_without_a_statement_line(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    pay = paid(acx, b, v, accounts, 7_000).json()
    assert post(acx, accounts, f"payments/{pay['id']}/mark-matched", note="").status_code == 422
    r = post(acx, accounts, f"payments/{pay['id']}/mark-matched", note="Bank confirmed by email")
    assert r.status_code == 200 and r.json()["bank_match_kind"] == "marked"
    assert post(acx, accounts, f"payments/{pay['id']}/mark-matched", note="x").status_code == 409
    r = post(acx, accounts, f"payments/{pay['id']}/unmark", reason="Email was for another one")
    assert r.status_code == 200 and r.json()["bank_match"] == "unmatched"


def test_the_same_statement_or_line_is_never_counted_twice(acx: Acx) -> None:
    _, _, _, accounts = setup(acx)
    first = csv_file(f"{D},NEFT,R1,100,", f"{D},NEFT,R2,200,")
    assert upload(acx, accounts, first).status_code == 201
    assert upload(acx, accounts, first, name="copy.csv").status_code == 409
    overlap = upload(acx, accounts, csv_file(f"{D},NEFT,R2,200,", f"{D},NEFT,R3,300,"))
    assert overlap.status_code == 201
    assert overlap.json()["lines_kept"] == 1
    assert "already in an earlier statement" in overlap.json()["problems"][0]


def test_excel_statements_with_excel_dates(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    pay = paid(acx, b, v, accounts, 3_210, utr="AXIS99").json()
    serial = str((TODAY - date(1899, 12, 30)).days)
    data = xlsx(
        [
            ["Value Date", "Description", "Chq / Ref No", "Withdrawal Amt", "Deposit Amt"],
            [serial, "RTGS AXIS99", "AXIS99", "3210.00", ""],
        ]
    )
    r = acx.client.post(
        "/api/v1/payables/bank-statements",
        files={"file": ("axis.xlsx", data, "application/vnd.ms-excel")},
        headers=accounts,
    )
    assert r.status_code == 201, r.text
    assert r.json()["matched_now"] == 1
    assert get(acx, accounts, f"payments/{pay['id']}").json()["bank_match"] == "matched"


def test_a_statement_needs_date_and_debit_columns(acx: Acx) -> None:
    _, _, _, accounts = setup(acx)
    r = upload(acx, accounts, csv_file("x,1", header="Narration,Amount"))
    assert r.status_code == 422 and "date column" in r.json()["detail"]
    r = upload(acx, accounts, csv_file(f"{D},x", header="Date,Narration"))
    assert r.status_code == 422 and "debit amount" in r.json()["detail"]


def test_rights_privacy_and_lines_kept_as_the_bank_sent_them(acx: Acx) -> None:
    b, _, _, accounts = setup(acx)
    upload(acx, accounts, csv_file(f"{D},NEFT,K1,100,"))
    _, pm = acx.member(b, "procurement_manager")
    assert get(acx, pm, "bank-statements").status_code == 200  # can look
    assert upload(acx, pm, csv_file(f"{D},NEFT,K2,100,")).status_code == 403  # cannot upload
    _, _, _, other_accounts = setup(acx)
    assert get(acx, other_accounts, "bank-lines").json() == []
    with pytest.raises(DBAPIError), owner_engine().begin() as conn:
        conn.execute(
            text("UPDATE bank_statement_lines SET amount_paise = 1 WHERE org_id = :o"),
            {"o": b.org_id},
        )


def test_reading_dates_and_amounts() -> None:
    assert parse_date("2026-12-01") == date(2026, 12, 1)
    assert parse_date("01-Dec-2026") == date(2026, 12, 1)
    assert parse_date("01/12/26") == date(2026, 12, 1)
    assert parse_date("46357") == date(2026, 12, 1)  # Excel day number
    assert parse_amount("1,23,456.70") == 12345670
    assert parse_amount("₹ 500") == 50000 and parse_amount("") == 0
    with pytest.raises(ValueError):
        parse_amount("five hundred")


def test_the_account_paid_from_and_a_different_amount_in_the_bank(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    pay = paid(acx, b, v, accounts, 25_000, utr="SBIN0009").json()
    bare = paid(acx, b, v, accounts, 400).json()
    upload(acx, accounts, csv_file(f"{D},NEFT,SBIN0009,24000,"))
    p = get(acx, accounts, f"payments/{pay['id']}").json()
    assert (p["bank_match"], p["amount_differs"]) == ("unmatched", True)
    assert p["bank_amount_paise"] == 24_000_00
    assert p["paid_from"] is None  # nobody has said the two are the same payment

    named = post(acx, accounts, f"payments/{pay['id']}/paid-from", paid_from="HDFC current 4471")
    assert named.json()["paid_from"] == "HDFC current 4471", named.text
    own = get(acx, accounts, "own-accounts").json()
    assert own == ["HDFC current 4471", "SBI current a/c"]

    missing = get(acx, accounts, "payments", without_utr=True).json()
    assert [x["id"] for x in missing] == [bare["id"]]
    register = get(acx, accounts, "payments.csv").text.splitlines()
    assert len(register) == 3 and "HDFC current 4471" in register[1] + register[2]
    party = get(acx, accounts, "parties").json()[0]
    assert party["pan"] == party["gstin"][2:12]
    assert party["last_paid_to"].endswith(pay["account_last4"])
