"""Market Rate Intelligence, lower panels: vendor quotes against the benchmark typed into
Material Master, and one material's rates side by side. The index is never turned into
rupees only for a material the company links to it (founder MR-1), and a missing figure is
named, never shown as zero."""

from __future__ import annotations

from datetime import date
from typing import Any

from tests.access_harness import Acx
from tests.test_market_rates import OPC, load, wpi_csv
from tests.test_purchase_orders import Ordered
from tests.test_quotations import Quoting
from tests.test_service_orders import licence

API = "/api/v1"
MR = f"{API}/market-rates/benchmarks"
BENCHMARK = 41_000  # paise a bag, typed in by a person (BRG-M8)


def _benchmark(acx: Acx, ready: Any, h: dict[str, str]) -> None:
    r = acx.client.put(
        f"{API}/materials/projects/{ready.project_id}/items/{ready.item_id}",
        json={"benchmark_rate_paise": BENCHMARK, "capex_rate_paise": 41_050},
        headers=h,
    )
    assert r.status_code in (200, 201), r.text


def test_an_open_quote_is_set_against_the_benchmark(acx: Acx) -> None:
    q = Quoting(acx)
    licence(q.ready.buyer, "market_rates.intelligence")
    _benchmark(acx, q.ready, q.h)
    q.quote(q.vendor_a, basic_rate_paise=40_000)
    q.quote(q.vendor_b, basic_rate_paise=50_000)
    l1 = next(x for x in q.comparison().json()["quotes"] if x["rank"] == 1)

    body = acx.client.get(MR, headers=q.h).json()
    [row] = body["rows"]
    assert row["benchmark_rate_paise"] == BENCHMARK
    assert row["benchmark_source"] == "Internal standard rate (no external index)"
    assert row["vendor_quoted_rate_paise"] == l1["landed_rate_paise"]
    expected = round((l1["landed_rate_paise"] - BENCHMARK) * 10000 / BENCHMARK)
    assert row["vs_market_bp"] == expected
    assert row["vs_market"] == (
        "above_market" if expected > 300 else "slightly_above" if expected > 0 else "at_or_below"
    )
    assert row["last_purchase_rate_paise"] is None  # nothing bought yet: not zero
    assert row["movement_12m_bp"] is None
    assert any(n.startswith("external_benchmark") for n in body["not_available"])

    one = acx.client.get(f"{MR}/{row['project_line_id']}", headers=q.h).json()
    rates = {s["key"]: s["rate_paise"] for s in one["sources"]}
    assert [s["key"] for s in one["sources"]] == [
        "previous_purchase",
        "supplier_average",
        "internal_standard",
        "tender",
        "capex",
        "external_benchmark",
        "vendor_quoted",
    ]
    assert rates["internal_standard"] == BENCHMARK and rates["capex"] == 41_050
    assert rates["tender"] is None and rates["external_benchmark"] is None
    assert rates["vendor_quoted"] == l1["landed_rate_paise"]


def test_an_awarded_rfq_shows_as_the_last_purchase_not_as_an_open_quote(acx: Acx) -> None:
    o = Ordered(acx)
    licence(o.ready.buyer, "market_rates.intelligence")
    _benchmark(acx, o.ready, o.h)
    order = o.only()

    [row] = acx.client.get(MR, headers=o.h).json()["rows"]
    assert row["vendor_quoted_rate_paise"] is None and row["vs_market_bp"] is None
    assert row["last_purchase_rate_paise"] == round(order["landed_value_paise"] / 4000)
    assert row["last_purchase_on"] == order["issued_at"][:10]

    one = acx.client.get(f"{MR}/{row['project_line_id']}", headers=o.h).json()
    assert one["purchases_counted"] == 1
    rates = {s["key"]: s["rate_paise"] for s in one["sources"]}
    assert (
        rates["previous_purchase"] == rates["supplier_average"] == row["last_purchase_rate_paise"]
    )


def test_an_unknown_line_is_not_found_and_the_rights_follow_the_screen(acx: Acx) -> None:
    q = Quoting(acx)
    b = q.ready.buyer
    licence(b, "market_rates.intelligence")
    r = acx.client.get(f"{MR}/00000000-0000-0000-0000-000000000000", headers=q.h)
    assert r.status_code == 404
    for role, code in (("procurement_officer", 200), ("ceo", 200), ("store_manager", 403)):
        _, h = acx.member(b, role)
        assert acx.client.get(MR, headers=h).status_code == code, role


def test_without_the_licence_the_panels_are_not_there(acx: Acx) -> None:
    q = Quoting(acx)
    assert acx.client.get(MR, headers=q.h).status_code == 404


def test_a_linked_material_gets_a_rupee_market_rate_moved_by_the_official_index(
    acx: Acx,
) -> None:
    """Founder MR-1: start from the Material Master rate, move it with the index; the
    company can change the link, the starting month and the starting rate."""
    q = Quoting(acx)
    b = q.ready.buyer
    licence(b, "market_rates.intelligence")
    _benchmark(acx, q.ready, q.h)
    q.quote(q.vendor_a, basic_rate_paise=40_000)
    # OPC cement: 100 in Jan 2023, one point more each month -> 117 in Jun 2024, 129 Jun 2025.
    assert load(acx, wpi_csv(date(2025, 6, 1), opc_step=1.0)).status_code == 200
    link = f"{API}/market-rates/links/{q.ready.item_id}"

    _, officer = acx.member(b, "procurement_officer")
    _, manager = acx.member(b, "procurement_manager")
    assert acx.client.put(link, json={"commodity_code": OPC}, headers=officer).status_code == 403
    bad = acx.client.put(link, json={"commodity_code": "999"}, headers=manager)
    assert bad.status_code == 422
    no_month = {"commodity_code": OPC, "base_month": "2019-01-01"}
    assert acx.client.put(link, json=no_month, headers=manager).status_code == 422

    # Linked today: the rupee rate starts at the Material Master rate.
    r = acx.client.put(link, json={"commodity_code": OPC}, headers=manager)
    assert r.status_code == 200 and str(r.json()["base_month"]) == "2025-06-01"
    [row] = acx.client.get(MR, headers=q.h).json()["rows"]
    assert row["benchmark_rate_paise"] == BENCHMARK
    assert row["external_benchmark"]["start_rate_from"] == "material_master"
    assert row["movement_12m_bp"] == round((129 - 117) * 10000 / 117)

    # From June 2024: moved by 129 / 117.
    r = acx.client.put(
        link, json={"commodity_code": OPC, "base_month": "2024-06-15"}, headers=manager
    )
    assert r.status_code == 200
    body = acx.client.get(MR, headers=q.h).json()
    [row] = body["rows"]
    moved = round(BENCHMARK * 129 / 117)
    assert row["benchmark_rate_paise"] == moved and row["internal_standard_rate_paise"] == BENCHMARK
    assert row["benchmark_source"].startswith("Official index: Ordinary Portland cement")
    assert row["vs_market_bp"] == round((row["vendor_quoted_rate_paise"] - moved) * 10000 / moved)
    assert not any(n.startswith("external_benchmark") for n in body["not_available"])
    one = acx.client.get(f"{MR}/{row['project_line_id']}", headers=q.h).json()
    rates = {s["key"]: s["rate_paise"] for s in one["sources"]}
    assert (rates["external_benchmark"], rates["internal_standard"]) == (moved, BENCHMARK)

    # The company types its own starting rate.
    r = acx.client.put(
        link,
        json={"commodity_code": OPC, "base_month": "2024-06-01", "base_rate_paise": 50_000},
        headers=b.admin,
    )
    assert r.status_code == 200
    [row] = acx.client.get(MR, headers=q.h).json()["rows"]
    assert row["benchmark_rate_paise"] == round(50_000 * 129 / 117)
    assert row["external_benchmark"]["start_rate_from"] == "company"
    links = acx.client.get(f"{API}/market-rates/links", headers=q.h).json()
    assert [(x["commodity_code"], x["base_rate_paise"]) for x in links] == [(OPC, 50_000)]

    # Removed: back to the Material Master benchmark.
    assert acx.client.delete(link, headers=manager).status_code == 204
    assert acx.client.delete(link, headers=manager).status_code == 409
    [row] = acx.client.get(MR, headers=q.h).json()["rows"]
    assert row["benchmark_rate_paise"] == BENCHMARK and row["external_benchmark"] is None
