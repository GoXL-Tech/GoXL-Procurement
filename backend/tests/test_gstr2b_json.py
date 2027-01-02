"""GSTR-2B as the JSON file the GST portal gives: read like the sheets, and refused safely
when it is empty, damaged or something else. Every name and number here is invented."""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlalchemy import text

from app.core.db import owner_engine
from app.modules.payables.gstr2b_json import InvalidGstr2b, read_gstr2b_json
from tests.access_harness import Acx
from tests.test_gst_verification import API, rows, three_bills, upload
from tests.test_payables import setup

GSTIN = "27ABCDE1234F1Z5"


def inv(no: Any = "INV-1", **changes: Any) -> dict[str, Any]:
    out = {"inum": no, "typ": "R", "dt": "05-11-2026", "val": 118000, "pos": "27", "rev": "N"}
    return out | {"txval": 100000, "igst": 18000.0, "cgst": 0, "sgst": 0, "cess": 0} | changes


def doc(*invoices: Any, ctin: Any = GSTIN, **sections: Any) -> dict[str, Any]:
    b2b = [{"ctin": ctin, "trdnm": "Invented Traders", "supprd": "112026", "inv": [*invoices]}]
    return {
        "gstin": "27ZZZZZ9999Z1Z9",
        "rtnprd": "112026",
        "version": "1.0",
        "itcsumm": {"itcavl": {}},
        "docdata": {"b2b": b2b, **sections},
    }


def send(acx: Acx, h: dict[str, str], content: Any, period: str | None = None) -> Any:
    data = content if isinstance(content, bytes) else json.dumps(content).encode()
    return acx.client.post(
        f"{API}/gstr2b",
        files={"file": ("2b.json", data, "application/json")},
        data={"period": period} if period else {},
        headers=h,
    )


def test_the_portal_json_is_matched_like_a_sheet(acx: Acx) -> None:
    _, v, _, accounts = setup(acx)
    three_bills(acx, accounts, v)
    content = doc(
        inv("INV-OK", igst=0, cgst=9000, sgst=9000),
        inv("inv-diff", igst=0, cgst=8000.0, sgst=8000.0),
        ctin=v.gstin,
        cdnr=[{"ctin": v.gstin, "nt": [{"ntnum": "CN-1"}]}],
    )
    r = send(acx, accounts, {"chksum": "x", "data": {"data": content}})
    assert r.status_code == 201, r.text
    body = r.json()
    assert (body["lines"], body["checked"], body["matched"], body["held_now"]) == (2, 3, 1, 2)
    assert body["problems"] == [
        "Not read: credit and debit notes (cdnr). Only B2B invoices are matched."
    ]
    got = rows(acx, accounts)
    assert got["INV-OK"]["status"] == "matched"
    assert got["INV-OK"]["tax_in_gstr2b_paise"] == 18_000_00
    assert got["INV-DIFF"]["status"] == "value_mismatch"
    assert got["INV-DIFF"]["tax_in_gstr2b_paise"] == 16_000_00
    assert got["INV-MISSING"]["status"] == "not_in_gstr2b"
    (kept,) = acx.client.get(f"{API}/gstr2b", headers=accounts).json()
    assert (kept["filename"], kept["period"], kept["lines"]) == ("2b.json", "2026-11", 2)
    with owner_engine().connect() as c:
        line = c.execute(
            text("SELECT * FROM gstr2b_lines WHERE upload_id = :u AND invoice_no = 'INV-OK'"),
            {"u": body["upload_id"]},
        ).one()
    assert (str(line.invoice_date), line.taxable_paise) == ("2026-11-05", 100_000_00)
    again = send(acx, accounts, {"chksum": "x", "data": {"data": content}})
    assert again.status_code == 409


def test_json_and_csv_give_the_same_result(acx: Acx) -> None:
    got = []
    for kind in ("json", "csv"):
        _, v, _, accounts = setup(acx)
        three_bills(acx, accounts, v)
        if kind == "json":
            r = send(acx, accounts, doc(inv("INV-OK"), inv("INV-DIFF", igst=1.5), ctin=v.gstin))
        else:
            lines = [
                f"{v.gstin},INV-OK,05-11-2026,100000,18000,0,0",
                f"{v.gstin},INV-DIFF,05-11-2026,100000,1.5,0,0",
            ]
            r = upload(acx, accounts, lines)
        assert r.status_code == 201, r.text
        keys = ("status", "tax_in_gstr2b_paise", "itc_eligible_paise", "itc_at_risk_paise")
        got.append({n: [x[k] for k in keys] for n, x in rows(acx, accounts).items()})
    assert got[0] == got[1]


BAD_FILES = {
    "cut short": (json.dumps(doc(inv())).encode()[:-20], "damaged"),
    "not UTF-8": (b'{"docdata": "\xff"}', "damaged"),
    "not a number": (b'{"docdata": {"b2b": []}, "x": NaN}', "damaged"),
    "nested too deep": (b"[" * 200_000, "damaged"),
    "an empty object": ({}, "not a GSTR-2B"),
    "a list": ([1, 2], "not a GSTR-2B"),
    "GSTR-2A": ({"data": {"b2b": [{"ctin": GSTIN, "inv": [inv()]}]}}, "not a GSTR-2B"),
    "no invoices": ({"data": {"docdata": {}}}, "no supplier invoices"),
    "wrong shapes": ({"docdata": {"b2b": {"a": 1}}}, "no supplier invoices"),
    "nothing readable": (doc(inv(igst="abc")), "igst is not a number"),
}


def test_a_bad_file_is_refused_and_nothing_is_kept(acx: Acx) -> None:
    _, _, _, accounts = setup(acx)
    for name, (content, why) in BAD_FILES.items():
        r = send(acx, accounts, content)
        assert r.status_code == 422 and why in r.json()["detail"], (name, r.text)
    r = send(acx, accounts, doc(inv()), period="2026-10")
    assert r.status_code == 422 and "2026-11" in r.json()["detail"]
    assert send(acx, accounts, b"").status_code == 422
    assert acx.client.get(f"{API}/gstr2b", headers=accounts).json() == []


def test_bad_lines_are_reported_and_the_good_ones_kept(acx: Acx) -> None:
    _, v, _, accounts = setup(acx)
    content = doc(
        inv("GOOD"),
        inv("NEG", igst=-1),
        inv("HUGE", igst=10**30),
        inv("BOOL", igst=True),
        inv("DATE", dt="31-02-2026"),
        inv("NUL\u0000"),
        {"inum": "NOTAX", "txval": 5},
        None,
        ctin=v.gstin,
    )
    content["docdata"]["b2b"].append({"ctin": "SHORT", "inv": [inv("GSTIN")]})
    r = send(acx, accounts, content)
    assert r.status_code == 201, r.text
    assert r.json()["lines"] == 1
    said = "\n".join(r.json()["problems"])
    assert len(r.json()["problems"]) == 8
    for part in (
        "NEG: igst is below zero",
        "HUGE: igst is too large",
        "BOOL: igst is not a number",
        "DATE: unreadable date",
        "no. 6 in the file: needs a 15-character GSTIN and an invoice number",
        "NOTAX: has no tax amounts",
        "no. 8 in the file: cannot be read",
        "GSTIN: needs a 15-character GSTIN",
    ):
        assert part in said, part


def test_amounts_kept_per_tax_rate_are_added_up() -> None:
    old = {"inum": 77, "dt": "05-11-2026", "val": 300}
    old["items"] = [
        {"num": 1, "rt": 5, "txval": 100.1, "igst": 5.01},
        {"num": 2, "rt": 18, "txval": 200.2, "igst": 36.04},
    ]
    found, period, problems = read_gstr2b_json(b"\xef\xbb\xbf" + json.dumps(doc(old)).encode())
    (name, row) = found[0]
    assert (name, period, problems) == ("invoice 77", "2026-11", [])
    assert (row["inum"], row["txval"], row["iamt"], row["camt"]) == ("77", "300.3", "41.05", "0")


def test_a_file_with_too_many_invoices_is_refused() -> None:
    data = json.dumps(doc(*[inv(f"I-{n}") for n in range(2001)])).encode()
    with pytest.raises(InvalidGstr2b, match="at most 2000"):
        read_gstr2b_json(data)


def test_only_accounts_may_upload_it_and_other_companies_never_see_it(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    _, pm = acx.member(b, "procurement_manager")
    content = doc(inv(), ctin=v.gstin)
    assert send(acx, pm, content).status_code == 403
    assert send(acx, accounts, content).status_code == 201
    _, _, _, other = setup(acx)
    assert acx.client.get(f"{API}/gstr2b", headers=other).json() == []
