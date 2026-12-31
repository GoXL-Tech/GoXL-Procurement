"""Market Rate Intelligence's forecast: month by month, and the next year from the last five
years' official prices (founder, 31 Dec 2026). The 2011-12 series gives the years before
April 2023, joined to the new one by the official method."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from typing import Any

import pytest
from sqlalchemy import text

from app.core.db import owner_engine
from app.modules.market_rates import forecast
from tests.access_harness import Acx
from tests.test_market_rates import API, HSD, OPC, PLATFORM, _months, _salt, company, load

NEW_FROM, OLD_FROM, OLD_TO = date(2023, 4, 1), date(2012, 4, 1), date(2026, 4, 1)


def grown(m: date) -> float:
    """100 in April 2012, 6 % a year."""
    return float(100 * 1.06 ** (((m.year - 2012) * 12 + m.month - 4) / 12))


def old_csv(first: date = OLD_FROM, last: date = OLD_TO) -> bytes:
    """The 2011-12 layout. OPC stands at 1.5 times the new series, diesel flat at 300."""
    months = _months(first, last)
    rows = [
        ["COMM_NAME", "COMM_CODE", "COMM_WT", *(f"INDX{m:%m%Y}" for m in months)],
        ["ALL COMMODITIES", "1000000000", "100", *[str(100 + next(_salt))] * len(months)],
        ["Ordinary Portland cement", OPC, "1.3", *(f"{grown(m) * 1.5:.1f}" for m in months)],
        ["HSD", HSD, "3.1", *["300.0"] * len(months)],
    ]
    return ("\n".join(",".join(r) for r in rows) + "\n").encode()


def new_csv(last: date = date(2026, 11, 1)) -> bytes:
    months = _months(NEW_FROM, last)
    rows = [
        ["Level", "Commodity Name", "Commodity Code", *(f"{m:%b-%y}" for m in months)],
        ["ALL", "All Commodities", "1000000000", *[str(100 + next(_salt))] * len(months)],
        ["Item", "Ordinary Portland Cement (OPC)", OPC, *(f"{grown(m):.1f}" for m in months)],
        ["Item", "High Speed Diesel (HSD)", "1202010005", *["150.0"] * len(months)],
    ]
    return ("\n".join(",".join(r) for r in rows) + "\n").encode()


@pytest.fixture(autouse=True)
def _own_files() -> Iterator[None]:
    """The figures are shared by every company: start with none and leave none."""

    def clear() -> None:
        with owner_engine().begin() as conn:
            conn.execute(text("TRUNCATE market_rate_imports CASCADE"))

    clear()
    yield
    clear()


def ask(acx: Acx, h: Any, code: str = OPC, **params: Any) -> Any:
    r = acx.client.get(f"{API}/materials/{code}/forecast", params=params, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def test_the_next_year_is_expected_from_the_last_five(acx: Acx) -> None:
    b = company(acx)
    assert load(acx, new_csv()).status_code == 200
    old = load(acx, old_csv())
    assert old.status_code == 200 and old.json()["used_for"] == "history"

    f = ask(acx, b.admin, by="year")
    years = {y["year"]: y for y in f["years"]}
    assert list(years) == [2022, 2023, 2024, 2025, 2026]
    assert (years[2026]["months"], years[2026]["complete"]) == (11, False)
    # 2022 comes from the old series, brought to the new one's level: still 6 % a year.
    assert years[2022]["change_pct"] == pytest.approx(6.0, abs=0.2)
    assert years[2023]["change_pct"] == pytest.approx(6.0, abs=0.2)
    assert f["joined_before"] == "2023-04-01" and f["history_from"] == "2012-04-01"
    assert f["comparison"]["years_compared"] == 5
    assert f["comparison"]["average_yearly_change_pct"] == pytest.approx(6.0, abs=0.1)
    assert (f["comparison"]["years_up"], f["comparison"]["years_down"]) == (5, 0)

    e = f["expected"]
    latest = f["latest"]["value"]
    assert e["year"] == 2027 and e["official_months"] == 0
    # The middle of 2027 is seven and a half months on, at half of 6 % a year.
    assert e["value"] == pytest.approx(latest * 1.03 ** (7.5 / 12), abs=0.2)
    assert e["low"] < e["value"] < e["high"] and 0 < e["typical_miss_pct"] < 5
    assert [p["year"] for p in f["past_forecasts"]] == [2022, 2023, 2024, 2025, 2026]
    assert all(p["miss_pct"] < 0 for p in f["past_forecasts"])  # it is the careful half


def test_the_monthly_view_and_the_yearly_one_agree(acx: Acx) -> None:
    b = company(acx)
    load(acx, new_csv(last=date(2026, 12, 1)))
    load(acx, old_csv())
    m = ask(acx, b.admin, by="month", history=60, rate_paise=40_000)
    assert len(m["points"]) == 60 and len(m["expected"]) == 12
    assert [p["joined"] for p in m["points"]].count(True) == 15  # Jan 2022 to Mar 2023
    assert m["points"][-1]["value_paise"] == 40_000
    first = m["expected"][0]
    assert first["label"] == "Jan 2027"
    assert first["same_month_last_year"] == pytest.approx(grown(date(2026, 1, 1)), abs=0.1)
    assert first["low"] < first["value"] < first["high"]
    assert first["value_paise"] == pytest.approx(
        40_000 * first["value"] / m["latest"]["value"], abs=20
    )
    year = ask(acx, b.admin, by="year")["expected"]
    average = sum(p["value"] for p in m["expected"]) / 12
    assert year["year"] == 2027 and year["value"] == pytest.approx(average, abs=0.1)
    # and so does the forecast beside the twelve-month chart
    chart = acx.client.get(f"{API}/materials/{OPC}", headers=b.admin).json()
    assert [p["value"] for p in chart["forecast"]["points"]] == [p["value"] for p in m["expected"]]
    assert len(ask(acx, b.admin, months=3)["expected"]) == 3
    # A past year of the old series can be opened on the chart.
    past = acx.client.get(f"{API}/materials/{OPC}", params={"year": 2019}, headers=b.admin).json()
    assert len(past["points"]) == 12 and all(p["joined"] for p in past["points"])


def test_a_flat_price_stays_flat_and_early_in_a_year_that_year_is_expected(acx: Acx) -> None:
    b = company(acx)
    load(acx, new_csv(last=date(2027, 2, 1)))
    load(acx, old_csv())
    f = ask(acx, b.admin, HSD, by="year")
    assert [y["year"] for y in f["years"]] == [2022, 2023, 2024, 2025, 2026]
    e = f["expected"]
    assert (e["year"], e["official_months"]) == (2027, 2)
    assert (e["value"], e["low"], e["high"], e["change_from_last_year_pct"]) == (150, 150, 150, 0)


def test_without_the_old_series_only_the_years_that_exist_are_compared(acx: Acx) -> None:
    b = company(acx)
    load(acx, new_csv())
    f = ask(acx, b.admin, by="year")
    assert [y["year"] for y in f["years"]] == [2023, 2024, 2025, 2026]
    assert f["comparison"]["years_compared"] == 3 and f["joined_before"] is None
    # An old file without the year both are compared over is not joined by a guess.
    assert load(acx, old_csv(last=date(2024, 6, 1))).status_code == 200
    assert ask(acx, b.admin, by="year")["years"] == f["years"]


def test_the_old_file_can_be_taken_out_and_is_never_the_latest(acx: Acx) -> None:
    b = company(acx)
    load(acx, new_csv())
    old = load(acx, old_csv()).json()["import_id"]
    assert acx.client.get(API, headers=b.admin).json()["source"]["latest_month"] == "2026-11-01"
    r = acx.client.post(
        f"{PLATFORM}/imports/{old}/remove", json={"reason": "wrong"}, headers=acx.platform_admin()
    )
    assert r.status_code == 204
    assert ask(acx, b.admin)["joined_before"] is None


def test_wrong_questions_are_refused(acx: Acx) -> None:
    b = company(acx)
    load(acx, new_csv())
    url = f"{API}/materials/{OPC}/forecast"
    for bad in ({"by": "week"}, {"months": 13}, {"history": 0}, {"rate_paise": 0}):
        assert acx.client.get(url, params=bad, headers=b.admin).status_code == 422, bad
    assert acx.client.get(f"{API}/materials/999/forecast", headers=b.admin).status_code == 404
    _, store = acx.member(b, "store_manager")
    assert acx.client.get(url, headers=store).status_code == 403


def test_a_short_history_is_held_at_the_latest_figure() -> None:
    points = [(m, 100.0 + i) for i, m in enumerate(_months(date(2026, 1, 1), date(2026, 8, 1)))]
    assert {p["value"] for p in forecast.next_months(points)} == {107.0}
    found = forecast.by_year(points)
    assert found["comparison"]["average_yearly_change_pct"] is None
    assert found["expected"]["value"] == 107.0 and found["expected"]["low"] is None
