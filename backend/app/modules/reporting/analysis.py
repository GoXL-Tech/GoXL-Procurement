"""Past Data & Forecast, "Analysis" tab: the prototype's figures, charts and category table
(`Hist.stats`, `Hist.filter`, and the render of the analysis tab).

Money is in paise. Averages are weighted (total amount / total quantity), as the
prototype's "weighted over all lines". Quantities and average prices are given only for one
category, because adding bags of cement to tonnes of steel means nothing.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from app.modules.reporting.history import PurchaseLine, today


def _filter(
    lines: Iterable[PurchaseLine],
    *,
    year: int | None = None,
    category: str | None = None,
    project: str | None = None,
) -> list[PurchaseLine]:
    return [
        x
        for x in lines
        if (year is None or x.purchase_date.year == year)
        and (category is None or x.category == category)
        and (project is None or x.project == project)
    ]


def _pct(now: float, before: float) -> float | None:
    return round((now - before) / before * 100, 1) if before else None


def stats(rows: list[PurchaseLine]) -> dict[str, Any]:
    qty = sum((x.qty for x in rows), Decimal(0))
    amount = sum(x.amount_paise for x in rows)
    vendors: Counter[str] = Counter()
    for x in rows:
        vendors[x.vendor or "-"] += x.amount_paise
    rates = [x.rate_paise for x in rows]
    uoms = sorted({x.uom for x in rows})
    return {
        "lines": len(rows),
        "qty": str(qty),
        "amount_paise": amount,
        "avg_rate_paise": int(amount / qty) if qty else None,
        "min_rate_paise": min(rates) if rates else None,
        "max_rate_paise": max(rates) if rates else None,
        "uom": "/".join(uoms),
        "top_vendor": vendors.most_common(1)[0][0] if vendors else None,
    }


def years(lines: list[PurchaseLine]) -> list[int]:
    """The prototype's three years (two past and this one), plus any older year imported."""
    cy = today().year
    return sorted({cy - 2, cy - 1, cy} | {x.purchase_date.year for x in lines})


def analysis(
    lines: list[PurchaseLine],
    *,
    year: int | None = None,
    category: str | None = None,
    project: str | None = None,
) -> dict[str, Any]:
    scoped = _filter(lines, project=project)
    rows = _filter(scoped, year=year, category=category)
    st = stats(rows)
    prev = stats(_filter(scoped, year=year - 1, category=category)) if year else None
    one = category is not None
    kpis = {
        "total_value_paise": st["amount_paise"],
        "purchase_lines": st["lines"],
        "qty": st["qty"] if one else None,
        "uom": st["uom"] if one else None,
        "avg_rate_paise": st["avg_rate_paise"] if one else None,
        "min_rate_paise": st["min_rate_paise"] if one else None,
        "max_rate_paise": st["max_rate_paise"] if one else None,
        "value_vs_previous_year_pct": (
            _pct(st["amount_paise"], prev["amount_paise"]) if prev and prev["lines"] else None
        ),
        "avg_rate_vs_previous_year_pct": (
            _pct(st["avg_rate_paise"] or 0, prev["avg_rate_paise"] or 0)
            if prev and prev["lines"] and one
            else None
        ),
    }
    ys = years(lines)
    # Monthly purchase value by year (the category filter applies, the year filter does not).
    monthly_by_year: dict[int, list[int | None]] = {}
    for y in ys:
        months: dict[int, int] = defaultdict(int)
        for x in _filter(scoped, year=y, category=category):
            months[x.purchase_date.month] += x.amount_paise
        monthly_by_year[y] = [months.get(m) for m in range(1, 13)]
    # The side chart: spend by category, or one category's monthly average price.
    in_year = _filter(scoped, year=year)
    if not one:
        by_cat: dict[str, int] = defaultdict(int)
        for x in in_year:
            by_cat[x.category] += x.amount_paise
        side = {
            "kind": "spend_by_category",
            "points": [
                {"category": k, "amount_paise": v}
                for k, v in sorted(by_cat.items(), key=lambda kv: -kv[1])
            ],
        }
    else:
        per: dict[int, list[Any]] = defaultdict(lambda: [Decimal(0), 0])
        for x in _filter(scoped, category=category):
            key = x.purchase_date.year * 100 + x.purchase_date.month
            per[key][0] += x.qty
            per[key][1] += x.amount_paise
        side = {
            "kind": "monthly_average_price",
            "points": [
                {"month": f"{k // 100}-{k % 100:02d}", "avg_rate_paise": int(a / q)}
                for k, (q, a) in sorted(per.items())
                if q
            ],
        }
    # Procurement by category for the year chosen (every category, whatever is filtered).
    groups: dict[str, list[PurchaseLine]] = defaultdict(list)
    for x in in_year:
        groups[x.category].append(x)
    total = sum(x.amount_paise for x in in_year)
    table = []
    for cat, cat_rows in groups.items():
        s = stats(cat_rows)
        pv = stats(_filter(scoped, year=year - 1, category=cat)) if year else None
        table.append(
            {
                "category": cat,
                "qty": s["qty"],
                "uom": s["uom"],
                "avg_rate_paise": s["avg_rate_paise"],
                "min_rate_paise": s["min_rate_paise"],
                "max_rate_paise": s["max_rate_paise"],
                "amount_paise": s["amount_paise"],
                "share_pct": round(s["amount_paise"] / total * 100, 1) if total else 0.0,
                "value_yoy_pct": (
                    _pct(s["amount_paise"], pv["amount_paise"]) if pv and pv["lines"] else None
                ),
                "avg_rate_yoy_pct": (
                    _pct(s["avg_rate_paise"] or 0, pv["avg_rate_paise"] or 0)
                    if pv and pv["lines"]
                    else None
                ),
                "top_vendor": s["top_vendor"],
            }
        )
    table.sort(key=lambda r: -r["amount_paise"])
    return {
        "years": ys,
        "current_year": today().year,
        "filters": {"year": year, "category": category, "project": project},
        "categories": sorted({x.category for x in lines}),
        "lines_total": len(lines),
        # Where the lines come from: "imported" (uploaded history) and "purchase_orders".
        "lines_by_source": dict(Counter(x.source for x in lines)),
        "kpis": kpis,
        "monthly_value_by_year": monthly_by_year,
        "side_chart": side,
        "by_category": table,
    }
