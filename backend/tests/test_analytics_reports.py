"""Analytics & Reports (prototype screen "reports"): the reports and the Management
analytics tab read the buying chain; what cannot be produced says why."""

from __future__ import annotations

from typing import Any

from tests.access_harness import Acx
from tests.test_purchase_orders import Ordered
from tests.test_service_orders import licence

API = "/api/v1"
REP = f"{API}/reporting"
TENDER = 42_000  # paise a bag, above the L1 vendor's 400 a bag


class Chain:
    """One issued purchase order for 4,000 bags, a tender rate on the material line."""

    def __init__(self, acx: Acx) -> None:
        self.acx = acx
        self.po = Ordered(acx)
        self.ready = self.po.ready
        self.b = self.ready.buyer
        self.h = self.b.admin
        licence(self.b, "reporting.insights")
        r = acx.client.put(
            f"{API}/materials/projects/{self.ready.project_id}/items/{self.ready.item_id}",
            json={"tender_rate_paise": TENDER, "capex_rate_paise": 41050, "approved_qty": "10000"},
            headers=self.h,
        )
        assert r.status_code in (200, 201), r.text
        self.order = self.po.only()

    def get(self, path: str, h: dict[str, str] | None = None, **params: Any) -> Any:
        return self.acx.client.get(f"{REP}/{path}", params=params, headers=h or self.h)

    def rows(self, key: str) -> list[dict[str, Any]]:
        r = self.get(f"reports/{key}")
        assert r.status_code == 200, r.text
        assert r.json()["available"] is True, r.json()
        return list(r.json()["rows"])


def test_reports_follow_the_prototype_and_name_what_is_missing(acx: Acx) -> None:
    c = Chain(acx)
    landed = c.order["landed_value_paise"]
    saving = TENDER * 4000 - landed

    cards = {r["id"]: r for r in c.get("reports").json()}
    assert len(cards) == 11
    assert all(card["available"] for card in cards.values())
    # the card is there; this company has no Bulk Orders licence, so the report says so
    assert cards["bulk_utilisation"]["available"]
    bulk = c.get("reports/bulk_utilisation").json()
    assert bulk["available"] is False and "licence" in bulk["reason"] and bulk["rows"] is None

    [project] = c.rows("project_wise")
    assert (project["requisitions"], project["rfqs"], project["pos"]) == (1, 1, 1)
    assert project["committed_paise"] == landed and project["savings_paise"] == saving
    assert project["legacy_committed_paise"] == 0

    quotes = c.rows("vendor_comparison")
    assert [q["rank"] for q in quotes] == ["L1", "L2"]
    [l123] = c.rows("l1_l2_l3")
    assert l123["l1"].endswith("@ ₹400") and l123["l3"] == "\u2013"

    [po] = c.rows("po_register")
    assert (po["po"], po["status"], po["qty"]) == (c.order["number"], "Issued", "4000.000")

    [mat] = c.rows("material_consumption")
    assert (mat["approved"], mat["ordered"], mat["pending"]) == (
        "10000.000",
        "4000.000",
        "6000.000",
    )
    assert mat["received"] is None  # Receive Material is not licensed here: not "0"

    [line] = c.rows("savings")
    assert (line["tender_rate_paise"], line["saving_paise"]) == (TENDER, saving)

    assert c.rows("pending_procurement") == []  # the only requisition is ordered
    assert c.rows("delivery_delay") == []  # due in 12 days

    # VP-1: the L1 vendor has the order; price is L1 / its own rate, so full marks. With
    # no goods receipt licensed, delivery and quality are left out and say why.
    perf = c.get("reports/vendor_performance").json()
    [score] = perf["rows"]
    assert (score["orders"], score["price_pct"]) == (1, "100.0")
    assert score["on_time_pct"] is None and score["quality_pct"] is None
    assert score["score"] is not None and set(perf["not_shown"]) == {"on_time_pct", "quality_pct"}

    budget = c.get("reports/budget_variance").json()
    assert budget["available"] is False and "CAPEX" in budget["reason"]  # not licensed


def test_a_report_exports_as_csv_and_the_export_is_recorded(acx: Acx) -> None:
    c = Chain(acx)
    r = c.get("reports/po_register/export.csv")
    assert r.status_code == 200, r.text
    head, row = r.text.strip().splitlines()
    assert head.startswith("PO,Date,Vendor")
    assert c.order["number"] in row
    assert f"{c.order['total_paise'] / 100:.2f}" in row  # rupees, not paise
    assert c.get("reports/vendor_performance/export.csv").status_code == 200
    events = acx.client.get(
        f"{API}/history/events", params={"action": "reporting.report_exported"}, headers=c.h
    ).json()["events"]
    assert sorted(e["subject_id"] for e in events) == ["po_register", "vendor_performance"]


def test_management_analytics(acx: Acx) -> None:
    c = Chain(acx)
    a = c.get("analytics").json()
    k = a["kpis"]
    landed = c.order["landed_value_paise"]
    assert k["total_procurement_value_paise"] == k["live_committed_paise"] == landed
    assert k["savings_vs_tender_paise"] == TENDER * 4000 - landed
    assert k["avg_cycle_days"] is not None and k["cycle_orders_counted"] == 1
    assert k["cycle_target_days"] is None and k["vendor_on_time_pct"] is None
    funnel = {f["stage"]: f["requisitions"] for f in a["funnel"]}
    assert funnel["po_issued"] == 1 and sum(funnel.values()) == 1
    assert a["committed_by_category"]  # the live order, by its guessed category
    # VP-1: both quoting vendors are scored (price and terms); on-time needs goods receipt
    bands = {d["band"]: d["vendors"] for d in a["vendor_score_distribution"]}
    assert list(bands) == ["< 70", "70-79", "80-89", "90+"] and sum(bands.values()) == 2
    assert "vendor_on_time_pct" in a["not_available"]
    assert "vendor_score_distribution" not in a["not_available"]


def test_who_may_see_analytics_and_reports(acx: Acx) -> None:
    c = Chain(acx)
    for role, code in (
        ("ceo", 200),
        ("procurement_manager", 200),
        ("accounts_finance", 200),
        ("procurement_officer", 403),
        ("store_manager", 403),
    ):
        _, h = acx.member(c.b, role)
        assert c.get("reports", h).status_code == code, role
        assert c.get("analytics", h).status_code == code, role


def test_without_the_licence_the_screen_is_not_there(acx: Acx) -> None:
    po = Ordered(acx)
    r = acx.client.get(f"{REP}/reports", headers=po.ready.buyer.admin)
    assert r.status_code == 404


def test_the_forecast_shows_the_live_project_boq_balance(acx: Acx) -> None:
    c = Chain(acx)  # 10,000 bags approved on an active project, 4,000 ordered
    f = c.get("forecast", category="Cement").json()
    [row] = f["by_category"]
    assert (row["uom"], row["live_boq_balance"]) == ("bag", "6000.000")
    assert row["plan_check"] in (
        "Expect additional demand from new projects",
        "BOQ balance covers most of the forecast",
    )


def test_what_was_bought_before_counts_as_ordered(acx: Acx) -> None:
    c = Chain(acx)
    path = f"{API}/materials/projects/{c.ready.project_id}/items/{c.ready.item_id}/opening"
    before = {"ordered_qty": "2500", "value_paise": 100_000_000}
    _, officer = acx.member(c.b, "ceo")
    assert acx.client.put(path, json=before, headers=officer).status_code == 403
    assert acx.client.put(path, json=before, headers=c.h).status_code == 200

    [mat] = c.rows("material_consumption")
    assert (mat["ordered"], mat["pending"]) == ("6500.000", "3500.000")

    more = c.get("analytics/more").json()
    assert "price_distribution" not in more, "two quotes: nothing to chart"
    assert more["cycle_time"] and more["top_vendors"]
    _, store = acx.member(c.b, "store_manager")
    assert c.get("analytics/more", store).status_code == 403
