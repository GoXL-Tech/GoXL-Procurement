"""Work done and client billing: measure, bill, upload a bill, certify, and who may see it."""

from __future__ import annotations

import io
import json
import zipfile
from typing import Any

import pytest

from app.core.principal import OrgKind
from app.core.sheets import read_workbook
from tests.access_harness import Acx, Buyer
from tests.conftest import Org
from tests.test_costing import ROWS, Site, xlsx
from tests.test_costing import buyer as costing_buyer

buyer = costing_buyer
URL = "/api/v1/client-billing"


@pytest.fixture
def site(acx: Acx, buyer: Buyer) -> Site:
    acx.world.entitle(Org(buyer.org_id, OrgKind.BUYER), "client_billing.running_bills")
    made = Site(acx, buyer)
    made.create(made.upload(ROWS))
    return made


def see(site: Site, **kw: Any) -> Any:
    return site.call("GET", f"{URL}/projects/{site.project}", **kw)


def measure(site: Site, want: int = 200, **done: str) -> Any:
    lines = {line["code"]: line["id"] for line in see(site)["lines"]}
    body = {"lines": [{"line_id": lines[c[1:]], "done": q} for c, q in done.items()]}
    return site.call("PUT", f"{URL}/projects/{site.project}/work", want, json=body)


def test_work_becomes_a_running_bill_and_is_never_billed_twice(site: Site) -> None:
    got = measure(site, l1="40", l3="100.5")
    assert got["done_paise"] == 40 * 8000_00 + 30150_00
    assert got["profit_paise"] == got["done_paise"] - got["planned_cost_paise"]
    assert got["next_bill"] == {
        "value_paise": 35015000,
        "retention_paise": 1750750,
        "payable_paise": 33264250,
    }
    raise_it = {"json": {"bill_date": "2027-01-31"}}
    bill = site.call("POST", f"{URL}/projects/{site.project}/bills", 201, **raise_it)
    assert (bill["name"], bill["value_paise"]) == ("RA-1", 35015000)
    assert [line["quantity"] for line in bill["lines"]] == ["40.000", "100.500"]
    site.call("POST", f"{URL}/projects/{site.project}/bills", 409, **raise_it)
    measure(site, 409, l1="39")  # 40 are on a bill already
    measure(site, l1="50")
    second = site.call("POST", f"{URL}/projects/{site.project}/bills", 201, **raise_it)
    assert second["lines"][0]["quantity"] == "10.000"

    # The client certifies less than was billed; the retention is held on what it certified.
    site.call("DELETE", f"{URL}/bills/{bill['id']}", 409)  # not the last one
    done = site.call(
        "POST",
        f"{URL}/bills/{bill['id']}/status",
        json={"status": "certified", "certified_paise": 30000000},
    )
    assert done["payable_paise"] == 28500000
    site.call("POST", f"{URL}/bills/{bill['id']}/status", json={"status": "paid"})
    site.call("DELETE", f"{URL}/bills/{second['id']}", 204)
    now = see(site)
    assert (now["received_paise"], now["billed_paise"]) == (28500000, 35015000)
    assert now["next_bill"]["value_paise"] == 10 * 8000_00


def test_a_companys_own_bill_is_checked_against_the_boq(site: Site) -> None:
    head = ["Sr. No.", "Particulars", "Unit", "BOQ Qty", "Quantity", None, "Rate", "Amount"]
    under = [None, None, None, None, "Previous", "This bill", None, "This bill"]
    rows = [
        ["Running bill"],
        [c or "" for c in head],
        [c or "" for c in under],
        ["1", "RCC M25 grade concrete in footings", "Cum", 100, 0, 30, 8000, 240000],
        ["2", "TMT reinforcement Fe500D", "MT", 10, 0, 12, 95000, 1140000],
        ["9", "Temporary fencing of the yard", "Rmt", 0, 0, 10, 50, 600],
        ["", "Total", "", "", "", "", "", 1380600],
    ]
    send = {"files": {"file": ("bill.xlsx", xlsx({"Bill": rows}))}}
    url = f"{URL}/projects/{site.project}/bills"
    got = site.call("POST", f"{url}/read", **send)
    assert got["value_paise"] == 138060000 and got["to_check"] == 2
    one, two, extra = got["lines"]
    assert one["checks"] == [] and one["line_id"]
    assert two["checks"] == ["Total 12 is more than the BOQ", "Rate differs from the BOQ"]
    assert extra["line_id"] is None and "Not in the BOQ: an extra item" in extra["checks"]
    assert "Amount is not quantity x rate" in extra["checks"]

    data = {
        "bill_number": "NI/07",
        "bill_date": "2027-02-01",
        "chosen": json.dumps({two["row"]: None}),
    }
    bill = site.call("POST", f"{url}/upload", 201, data=data, **send)
    assert bill["value_paise"] == 138060000 and bill["lines"][1]["line_id"] is None
    site.call("POST", f"{url}/upload", 409, data={**data, "bill_number": "ni/07"}, **send)
    work = {line["code"]: line for line in see(site)["lines"]}
    assert (work["1"]["done"], work["2"]["done"]) == ("30.000", "0")
    assert site.call("GET", f"{URL}/bills/{bill['id']}/file")["url"]

    sheet = site.acx.client.get(
        f"{URL}/projects/{site.project}/format.xlsx", headers=site.b.admin
    ).content
    [(name, kept)] = read_workbook(sheet)
    assert (name, kept[1][3:7]) == ("RA bill", ["100.000", "30.000", "", "8000"])
    assert b"<f>F2*G2</f>" in zipfile.ZipFile(io.BytesIO(sheet)).read("xl/worksheets/sheet1.xml")


def test_who_may_see_and_bill(acx: Acx, site: Site) -> None:
    see(site, as_=site.role("ceo"))
    measured = {"json": {"lines": [{"line_id": site.project, "done": "1"}]}}
    site.call("PUT", f"{URL}/projects/{site.project}/work", 403, as_=site.role("ceo"), **measured)
    see(site, want=403, as_=site.role("store_manager"))
    other = acx.buyer()
    acx.world.entitle(
        Org(other.org_id, OrgKind.BUYER), "client_billing.running_bills", "costing.control"
    )
    see(site, want=404, as_=other.admin)
