"""Market Rate Intelligence: official WPI price indices loaded once by GoXL, read by every
company (price movement, the 12 months of one material, its forecast), and who may do what.

The figures are shared by every company, so each test loads its own file (the newest file
still in force is what everyone reads).
"""

from __future__ import annotations

import itertools
import uuid
from datetime import date
from typing import Any

from sqlalchemy import text

from app.core.db import owner_engine
from app.modules.market_rates import service
from app.modules.market_rates.basket import BASKET, BY_CODE, OFFICIAL_ITEM
from tests.access_harness import Acx, Buyer
from tests.test_service_orders import licence

API = "/api/v1/market-rates"
PLATFORM = "/api/v1/platform/market-rates"
OPC, HSD, BRICKS = "1313050003", "1202000005", "1313020003"  # this suite's own codes
_salt = itertools.count(1)


def _months(first: date, last: date) -> list[date]:
    out, m = [], first
    while m <= last:
        out.append(m)
        m = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
    return out


def wpi_csv(last: date = date(2025, 6, 1), *, opc_step: float = 1.0) -> bytes:
    """The official layout (2022-23 series): Level, Commodity Name, Commodity Code, Commodity
    Weight, then one column per month (Apr-23). OPC cement climbs from 100 by `opc_step` a
    month; diesel is flat at 150; a row the screen does not follow carries a fresh number so
    every file is a new file."""
    months = _months(date(2023, 1, 1), last)
    head = ["Level", "Commodity Name", "Commodity Code", "Commodity Weight"]
    head += [f"{m:%b-%y}" for m in months]
    rows = [
        ["ALL", "All Commodities", "1000000000", "100"] + [str(100 + next(_salt))] * len(months),
        ["Item", "Ordinary Portland Cement (OPC)", "1313050003", "1.1"]
        + [f"{100 + i * opc_step:.1f}" for i in range(len(months))],
        ["Item", "High Speed Diesel (HSD)", "1202010005", "3.1"] + ["150.0"] * len(months),
    ]
    return ("\n".join(",".join(r) for r in [head, *rows]) + "\n").encode()


def company(acx: Acx) -> Buyer:
    b = acx.buyer()
    licence(b, "market_rates.intelligence")
    return b


def load(acx: Acx, data: bytes, *, confirm: bool = True, headers: Any = None) -> Any:
    return acx.client.post(
        f"{PLATFORM}/wpi/import",
        files={"file": ("monthly_index.csv", data, "text/csv")},
        data={"confirm": "true" if confirm else "false"},
        headers=headers or acx.platform_admin(),
    )


def test_a_preview_saves_nothing_and_the_loaded_file_is_what_companies_read(acx: Acx) -> None:
    b = company(acx)
    data = wpi_csv()
    p = load(acx, data, confirm=False)
    assert p.status_code == 200, p.text
    body = p.json()
    assert body["saved"] is False and body["materials_found"] == 2
    assert (body["first_month"], body["last_month"]) == ("2023-01-01", "2025-06-01")
    assert {m["code"] for m in body["materials_missing"]} >= {BRICKS}

    r = load(acx, data)
    assert r.status_code == 200 and r.json()["saved"] is True
    assert load(acx, data).status_code == 409, "the same file twice"

    view = acx.client.get(API, headers=b.admin).json()
    assert view["source"]["latest_month"] == "2025-06-01"
    assert "Economic Adviser" in view["source"]["publisher"]
    cards = {c["code"]: c for c in view["materials"]}
    assert set(cards) == {OPC, HSD}
    opc = cards[OPC]
    # 30 months from 100: June 2025 is 129, May 128, June 2024 117.
    assert (opc["value"], opc["group"], opc["provisional"]) == (129.0, "Cement", True)
    assert opc["change_month_pct"] == round((129 - 128) / 128 * 100, 1)
    assert opc["change_12_months_pct"] == round((129 - 117) / 117 * 100, 1)
    assert (opc["low_12_months"], opc["high_12_months"]) == (118.0, 129.0)
    assert cards[HSD]["change_12_months_pct"] == 0.0

    fuel = acx.client.get(API, params={"group": "Fuel & Lubricants"}, headers=b.admin).json()
    assert [c["code"] for c in fuel["materials"]] == [HSD]
    assert acx.client.get(API, params={"group": "Gold"}, headers=b.admin).status_code == 422


def test_one_material_shows_twelve_months_or_a_calendar_year_and_a_forecast(acx: Acx) -> None:
    b = company(acx)
    assert load(acx, wpi_csv()).status_code == 200
    r = acx.client.get(f"{API}/materials/{OPC}", headers=b.admin)
    assert r.status_code == 200, r.text
    m = r.json()
    assert m["period"]["from"] == "2024-07-01" and m["period"]["to"] == "2025-06-01"
    assert len(m["points"]) == 12 and m["points"][-1]["label"] == "Jun 2025"
    assert [p["provisional"] for p in m["points"][-3:]] == [False, True, True]
    assert m["summary"]["low"] == 118.0 and m["summary"]["high"] == 129.0

    ahead = m["forecast"]["points"]
    assert len(ahead) == 12 and ahead[0]["month"] == "2025-07-01"
    assert ahead[0]["value"] == 130.0, "a steady climb of 1 a month carries on"
    assert all(129 * 0.85 <= p["value"] <= 129 * 1.2 for p in ahead), "held near the latest"
    assert ahead[-1]["value"] == 141.0, "twelve more months of the same climb"

    year = acx.client.get(f"{API}/materials/{OPC}", params={"year": 2024}, headers=b.admin).json()
    assert [p["label"] for p in year["points"]][0::11] == ["Jan 2024", "Dec 2024"]
    assert year["summary"]["change_pct"] == round((123 - 112) / 112 * 100, 1)
    assert year["years"][:3] == [2025, 2024, 2023]
    assert acx.client.get(f"{API}/materials/{BRICKS}", headers=b.admin).status_code == 404
    assert acx.client.get(f"{API}/materials/999", headers=b.admin).status_code == 404


def test_a_falling_price_is_forecast_down_but_never_below_85_percent(acx: Acx) -> None:
    b = company(acx)
    assert load(acx, wpi_csv(opc_step=-2.0)).status_code == 200
    m = acx.client.get(f"{API}/materials/{OPC}", headers=b.admin).json()
    latest = m["points"][-1]["value"]
    assert latest == 42.0
    assert [p["value"] for p in m["forecast"]["points"]][-1] == round(latest * 0.85, 1)
    assert m["forecast"]["change_pct"] == -15.0


def test_a_wrong_file_is_taken_out_and_the_one_before_is_read_again(acx: Acx) -> None:
    b = company(acx)
    platform = acx.platform_admin()
    assert load(acx, wpi_csv(last=date(2025, 5, 1)), headers=platform).status_code == 200
    wrong = load(acx, wpi_csv(last=date(2025, 6, 1)), headers=platform).json()["import_id"]
    assert acx.client.get(API, headers=b.admin).json()["source"]["latest_month"] == "2025-06-01"

    url = f"{PLATFORM}/imports/{wrong}/remove"
    assert acx.client.post(url, json={"reason": ""}, headers=platform).status_code == 422
    r = acx.client.post(url, json={"reason": "provisional file"}, headers=platform)
    assert r.status_code == 204, r.text
    assert acx.client.post(url, json={"reason": "again"}, headers=platform).status_code == 409
    assert acx.client.get(API, headers=b.admin).json()["source"]["latest_month"] == "2025-05-01"

    listed = {i["id"]: i for i in acx.client.get(f"{PLATFORM}/imports", headers=platform).json()}
    assert (
        listed[wrong]["removed"] is True and listed[wrong]["removed_reason"] == "provisional file"
    )
    assert sum(i["in_use"] for i in listed.values()) == 1


def test_files_that_are_not_the_official_index_are_refused(acx: Acx) -> None:
    assert load(acx, b"", confirm=False).status_code == 422
    assert load(acx, b"Date,Description\n2025-01-01,cement\n", confirm=False).status_code == 422
    no_months = b"Commodity Name,Commodity Code\nOrdinary Portland Cement (OPC),1313050003\n"
    assert load(acx, no_months, confirm=False).status_code == 422
    nothing_followed = b"Commodity Name,Commodity Code,Jan-25\nGold,1100000001,90\n"
    assert load(acx, nothing_followed, confirm=False).status_code == 422


def test_who_may_read_and_who_may_load(acx: Acx) -> None:
    b = company(acx)
    assert load(acx, wpi_csv()).status_code == 200
    for role in ("procurement_manager", "procurement_officer", "ceo"):  # CEO: founder MR-2
        _, h = acx.member(b, role)
        assert acx.client.get(API, headers=h).status_code == 200, role
    for role in ("store_manager", "accounts_finance"):
        _, h = acx.member(b, role)
        assert acx.client.get(API, headers=h).status_code == 403, role
    # A company, even its Super Admin, cannot load the shared figures: the door is not there.
    assert load(acx, wpi_csv(), headers=b.admin).status_code == 404
    assert acx.client.get(f"{PLATFORM}/imports", headers=b.admin).status_code == 404


def _file(*rows: tuple[str, str, str]) -> bytes:
    lines = ["Level,Commodity Name,Commodity Code,Commodity Weight,Oct-26,Nov-26"]
    return "\n".join(lines + [f"Item,{n},{c},1,{v},{v}" for n, c, v in rows]).encode()


def test_a_reused_code_never_gives_a_material_another_materials_figures() -> None:
    """The 2022-23 series gave old codes to other items: 1313020003 was plain bricks and is
    refractory cement now; the PPC and slag cement codes were exchanged."""
    parsed = service.parse_wpi(
        _file(
            ("Refractory cements mortars concretes", "1313020003", "105.7"),
            ("Plain bricks", "1313020004", "108.7"),
            ("Portland Pozzolana Cement (PPC)", "1313050004", "95.1"),
            ("Dry slag/slag Cement", "1313050005", "97.2"),
        )
    )
    latest = {BY_CODE[c].name: float(s[date(2026, 11, 1)]) for c, s in parsed["points"].items()}
    assert latest == {"Plain bricks": 108.7, "Pozzolana cement (PPC)": 95.1, "Slag cement": 97.2}

    # A code whose item changes again is reported missing, not read.
    changed = service.parse_wpi(
        _file(("Marble", "1313020004", "50"), ("Plywood board", "1307020002", "123.1"))
    )
    assert BRICKS in changed["missing"] and BRICKS not in changed["points"]


def test_the_materials_and_codes_companies_use_did_not_change() -> None:
    assert len(BASKET) == len(BY_CODE) == 33
    assert BY_CODE["1314040004"].name == "Angles, channels and sections"
    assert set(OFFICIAL_ITEM) == set(BY_CODE), "every material has an official item"


def test_a_month_excel_keeps_as_a_date_is_read_too() -> None:
    data = b"Commodity Name,Commodity Code,46327\nPlain bricks,1313020004,108.7\n"
    assert service.parse_wpi(data)["last_month"] == date(2026, 11, 1)


def test_the_old_series_is_refused_and_never_replaces_the_new_one(acx: Acx) -> None:
    b = company(acx)
    old = b"COMM_NAME,COMM_CODE,COMM_WT,INDX042026\nOPC,1313050003,0.5,132.7\n"
    r = load(acx, old, confirm=False)
    assert r.status_code == 422 and "2011-12" in r.text

    assert load(acx, wpi_csv()).status_code == 200
    # An old-series file loaded later, as a database from before the change could hold.
    with owner_engine().begin() as conn:
        i = uuid.uuid4()
        conn.execute(
            text(
                "INSERT INTO market_rate_imports (id, source, sha256, filename, first_month,"
                " last_month, commodities, imported_by, imported_at) VALUES (:i, 'wpi', :h,"
                " 'old.xls', '2026-04-01', '2026-04-01', 1, :i, now() + interval '1 second')"
            ),
            {"i": i, "h": i.bytes * 2},
        )
    source = acx.client.get(API, headers=b.admin).json()["source"]
    assert (source["measure"], source["latest_month"]) == ("index (2022-23 = 100)", "2025-06-01")
