"""Past Data & Forecast (prototype screen "history"): import, analysis, forecast, rights.

Dates are worked out from today so the tests hold in any year. Money is in paise.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.core.principal import OrgKind
from app.core.registry_state import get_registry
from app.modules.reporting.history import today
from app.modules.reporting.public import (
    PurchaseLine,
    register_purchase_source,
    unregister_purchase_source,
)
from app.platform.relay.public import drain
from tests.access_harness import Acx, Buyer
from tests.conftest import Org
from tests.test_purchase_orders import Ordered
from tests.test_service_orders import licence

API = "/api/v1/reporting"
CY = today().year
HEAD = "Date,Description,Category,Qty,UoM,Rate,Amount,Vendor,Project\n"
# This year's rows are dated 1 January: never in the future, whatever day the tests run
# (a later January date failed every run in the first days of the year, as a future date).
FILE = (
    HEAD
    + f"{CY - 1}-01-01,OPC 53 cement,Cement,1000,Bag,350,,Acme Cement,EPC-1\n"
    + f"{CY}-01-01,OPC 53 cement,Cement,1000,Bag,385,,Acme Cement,EPC-1\n"
    + f'{CY}-01-01,TMT bars 12mm,,10,MT,"60,000",,Steel Co,EPC-2\n'
    + "someday,Broken row,,1,Nos,1,,,\n"
    + "2099-01-01,Future row,,1,Nos,1,,,\n"
)


def buyer(acx: Acx) -> Buyer:
    """A company with Past Data & Forecast, and what it stands on (purchase orders)."""
    b = acx.buyer()
    licence(b, *sorted(get_registry().closure({"reporting.insights"})))
    return b


def send(
    acx: Acx,
    h: dict[str, str],
    *,
    csv: str | None = None,
    pasted: str | None = None,
    confirm: bool = False,
    name: str = "history.csv",
) -> Any:
    files = {"file": (name, csv.encode(), "text/csv")} if csv is not None else None
    data: dict[str, str] = {"confirm": "true" if confirm else "false"}
    if pasted is not None:
        data["pasted"] = pasted
    return acx.client.post(f"{API}/history/import", files=files, data=data, headers=h)


def analysis(acx: Acx, h: dict[str, str], **params: Any) -> dict[str, Any]:
    r = acx.client.get(f"{API}/history/analysis", params=params, headers=h)
    assert r.status_code == 200, r.text
    return dict(r.json())


def test_a_preview_saves_nothing_and_confirm_imports_the_readable_lines(acx: Acx) -> None:
    b = buyer(acx)
    r = send(acx, b.admin, csv=FILE)
    assert r.status_code == 200, r.text
    p = r.json()
    assert (p["rows_read"], p["valid_lines"], p["skipped_count"], p["saved"]) == (5, 3, 2, False)
    assert p["skipped"][0].startswith("line 5:") and "future" in p["skipped"][1]
    assert p["guessed_categories"] == 1
    assert p["total_paise"] == 350_00_000 + 385_00_000 + 600_00_000
    assert acx.client.get(f"{API}/history/imports", headers=b.admin).json() == []

    r = send(acx, b.admin, csv=FILE, confirm=True)
    assert r.status_code == 200 and r.json()["saved"] is True
    [batch] = acx.client.get(f"{API}/history/imports", headers=b.admin).json()
    assert (batch["lines"], batch["removed"], batch["filename"]) == (3, False, "history.csv")
    lines = acx.client.get(f"{API}/history/lines", headers=b.admin).json()
    tmt = next(x for x in lines if x["description"] == "TMT bars 12mm")
    assert (tmt["category"], tmt["category_guessed"]) == ("Reinforcement Steel", True)
    elsewhere = acx.client.get(
        f"{API}/history/lines", params={"project": "NO-SUCH"}, headers=b.admin
    )
    assert elsewhere.json() == [], "another project has no line"
    assert (tmt["qty"], tmt["rate_paise"], tmt["amount_paise"]) == ("10.000", 60_000_00, 600_000_00)
    assert "reporting.history_imported" in [a for a, _ in acx.audit(b.org_id)]
    assert send(acx, b.admin, csv=FILE, confirm=True).status_code == 409  # the same file twice


def test_bad_imports_are_refused(acx: Acx) -> None:
    b = buyer(acx)
    assert send(acx, b.admin).status_code == 422  # nothing given
    assert send(acx, b.admin, csv="Amount,Vendor\n1,x\n").status_code == 422  # no Date column
    only_bad = HEAD + "someday,Broken,,1,Nos,1,,,\n"
    assert send(acx, b.admin, csv=only_bad, confirm=True).status_code == 422
    t = acx.client.get(f"{API}/history/template", headers=b.admin)
    assert t.status_code == 200 and t.text.startswith("Date,Description,Category")


def test_pasted_rows_import_with_a_guessed_category(acx: Acx) -> None:
    b = buyer(acx)
    pasted = f"{CY}-01-01, Diesel HSD, Ltr, 500, 95, Fuel Depot, EPC-3\n\n"
    r = send(acx, b.admin, pasted=pasted, confirm=True)
    assert r.status_code == 200, r.text
    [line] = acx.client.get(f"{API}/history/lines", headers=b.admin).json()
    assert (line["category"], line["uom"], line["amount_paise"]) == (
        "Fuel & Lubricants",
        "Ltr",
        47_500_00,
    )
    assert (line["vendor_name"], line["project_code"]) == ("Fuel Depot", "EPC-3")


def test_analysis_figures_follow_the_prototype(acx: Acx) -> None:
    b = buyer(acx)
    send(acx, b.admin, csv=FILE, confirm=True)
    a = analysis(acx, b.admin, year=CY)
    k = a["kpis"]
    assert (k["total_value_paise"], k["purchase_lines"]) == (985_000_00, 2)
    assert k["value_vs_previous_year_pct"] == 181.4  # 9.85 lakh vs 3.5 lakh
    assert k["qty"] is None and k["avg_rate_paise"] is None  # no qty across categories
    assert {CY - 2, CY - 1, CY} <= set(a["years"])
    assert a["monthly_value_by_year"][str(CY)][0] == 985_000_00
    assert a["side_chart"]["kind"] == "spend_by_category"
    steel, cement = a["by_category"]
    assert (steel["category"], steel["share_pct"]) == ("Reinforcement Steel", 60.9)
    assert (cement["share_pct"], cement["value_yoy_pct"], cement["avg_rate_yoy_pct"]) == (
        39.1,
        10.0,
        10.0,
    )
    assert cement["top_vendor"] == "Acme Cement" and steel["value_yoy_pct"] is None

    c = analysis(acx, b.admin, year=CY, category="Cement")["kpis"]
    assert (c["qty"], c["uom"], c["avg_rate_paise"]) == ("1000.000", "Bag", 385_00)
    assert c["avg_rate_vs_previous_year_pct"] == 10.0
    one = analysis(acx, b.admin, category="Cement")
    assert one["side_chart"]["kind"] == "monthly_average_price"
    assert [p["avg_rate_paise"] for p in one["side_chart"]["points"]] == [350_00, 385_00]
    assert analysis(acx, b.admin, project="EPC-2")["kpis"]["total_value_paise"] == 600_000_00


def months_back(n: int) -> date:
    idx = CY * 12 + today().month - 1 - n
    return date(idx // 12, idx % 12 + 1, 15)


def test_a_flat_history_forecasts_the_same_again(acx: Acx) -> None:
    b = buyer(acx)
    rows = "".join(
        f"{months_back(n).isoformat()},OPC 53 cement,Bag,100,400,Acme,EPC-1\n" for n in range(1, 27)
    )
    assert send(acx, b.admin, pasted=rows, confirm=True).status_code == 200
    r = acx.client.get(f"{API}/forecast", params={"category": "Cement"}, headers=b.admin)
    assert r.status_code == 200, r.text
    f = r.json()
    k = f["kpis"]
    assert (k["forecast_qty"], k["uom"], k["forecast_avg_price_paise"]) == (1200, "Bag", 400_00)
    assert (k["forecast_12m_paise"], k["last_12m_paise"], k["change_pct"]) == (
        480_000_00,
        480_000_00,
        0.0,
    )
    assert len(f["months"]) == 12 and len(f["history"]) == 24
    # Material Master is there but no live project has cement in its BOQ.
    assert f["by_category"][0]["live_boq_balance"] == "0.000"
    assert f["by_category"][0]["plan_check"] == "No live BOQ - rely on forecast"
    every = acx.client.get(f"{API}/forecast", headers=b.admin).json()
    assert every["kpis"]["categories"] == 1 and "qty" not in every["months"][0]


def test_a_removed_import_leaves_every_figure(acx: Acx) -> None:
    b = buyer(acx)
    batch = send(acx, b.admin, csv=FILE, confirm=True).json()["batch_id"]
    path = f"{API}/history/imports/{batch}/remove"
    assert acx.client.post(path, json={"reason": " "}, headers=b.admin).status_code == 422
    r = acx.client.post(path, json={"reason": "Wrong year in the file"}, headers=b.admin)
    assert r.status_code == 204, r.text
    assert analysis(acx, b.admin)["lines_total"] == 0
    assert acx.client.get(f"{API}/history/lines", headers=b.admin).json() == []
    [row] = acx.client.get(f"{API}/history/imports", headers=b.admin).json()
    assert row["removed"] is True and row["removed_reason"] == "Wrong year in the file"
    assert acx.client.post(path, json={"reason": "again"}, headers=b.admin).status_code == 409
    unknown = f"{API}/history/imports/{uuid.uuid4()}/remove"
    assert acx.client.post(unknown, json={"reason": "x"}, headers=b.admin).status_code == 404


def test_who_may_view_and_who_may_import(acx: Acx) -> None:
    b = buyer(acx)
    _, ceo = acx.member(b, "ceo")
    assert acx.client.get(f"{API}/history/analysis", headers=ceo).status_code == 200
    assert acx.client.get(f"{API}/forecast", headers=ceo).status_code == 200
    assert send(acx, ceo, csv=FILE).status_code == 403  # import is Super Admin only
    _, store = acx.member(b, "store_manager")
    assert acx.client.get(f"{API}/history/analysis", headers=store).status_code == 403
    unlicensed = acx.buyer()
    assert acx.client.get(f"{API}/forecast", headers=unlicensed.admin).status_code != 200


def test_each_company_sees_only_its_own_history(acx: Acx) -> None:
    b, other = buyer(acx), buyer(acx)
    send(acx, b.admin, csv=FILE, confirm=True)
    assert analysis(acx, other.admin)["lines_total"] == 0
    assert acx.client.get(f"{API}/history/imports", headers=other.admin).json() == []
    # The same file is a fresh import for another company.
    assert send(acx, other.admin, csv=FILE, confirm=True).status_code == 200


@pytest.fixture
def live_source() -> Any:
    line = PurchaseLine(
        date(CY, 1, 1),
        "Valves",
        "Gate valve 4in",
        "Nos",
        Decimal(4),
        5_000_00,
        20_000_00,
        "Valve House",
        "EPC-9",
        "purchase_orders",
    )
    register_purchase_source("purchase_orders", lambda db: [line])
    yield
    unregister_purchase_source("purchase_orders")


def test_live_purchases_offered_by_another_module_are_counted(acx: Acx, live_source: Any) -> None:
    b = buyer(acx)
    a = analysis(acx, b.admin, year=CY)
    assert a["kpis"]["total_value_paise"] == 20_000_00
    assert [r["category"] for r in a["by_category"]] == ["Valves"]


def test_purchase_orders_made_in_the_suite_are_counted_until_cancelled(acx: Acx) -> None:
    """A purchase order issued in the suite joins the figures beside the imported history;
    a repeated delivery counts it once; cancelling it takes it out again."""
    po = Ordered(acx)
    acx.world.entitle(Org(po.ready.buyer.org_id, OrgKind.BUYER), "reporting.insights")
    drain()
    drain()  # nothing new: the copy is taken once

    a = analysis(acx, po.h, year=CY, category="Cement")
    assert a["lines_by_source"] == {"purchase_orders": 1}
    assert a["kpis"]["total_value_paise"] == 4000 * 40_000
    assert a["kpis"]["qty"] == "4000.000" and a["kpis"]["uom"] == "bag"
    assert a["kpis"]["avg_rate_paise"] == 40_000
    [row] = a["by_category"]
    assert row["top_vendor"] is not None and row["top_vendor"] != "-"

    r = po.cancel(po.only()["id"], reason="ordered twice by mistake")
    assert r.status_code == 200, r.text
    drain()
    a = analysis(acx, po.h, year=CY)
    assert a["lines_total"] == 0 and a["kpis"]["total_value_paise"] == 0
