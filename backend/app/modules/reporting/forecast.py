"""Past Data & Forecast, "AI forecast" tab: the prototype's statistical model (`Hist.forecast`).

It is a statistical model, not a language model, as the prototype's note says: from the
last 24 complete months, a seasonal index per calendar month (never below 0.4), a straight
trend through the de-seasonalised quantity, and a straight price trend through the last 18
monthly average prices, held between 85 % and 120 % of the latest price. Twelve months ahead.

One forecast per category (quantities of different units are never added). "All
categories" is the sum of the categories' values; its quantity is not given.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from app.modules.reporting.history import PurchaseLine, today

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
HISTORY_MONTHS = 24
PRICE_MONTHS = 18


def _shift(year: int, month: int, by: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + by
    return index // 12, index % 12 + 1


def _ols(ys: list[float]) -> tuple[float, float]:
    """Least-squares line through (0, y0), (1, y1) ... -> (a, b)."""
    n = len(ys)
    if n == 0:
        return 0.0, 0.0
    mx, my = (n - 1) / 2, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in range(n))
    sxy = sum((x - mx) * (y - my) for x, y in zip(range(n), ys, strict=True))
    b = sxy / sxx if sxx else 0.0
    return my - b * mx, b


def _keys(on: date) -> list[tuple[int, int]]:
    return [_shift(on.year, on.month, -i) for i in range(HISTORY_MONTHS, 0, -1)]


def model(lines: list[PurchaseLine], on: date, months: int = 12) -> dict[str, Any]:
    """The prototype's forecast for one category's purchase lines."""
    monthly: dict[tuple[int, int], list[float]] = defaultdict(lambda: [0.0, 0.0])
    for x in lines:
        m = monthly[(x.purchase_date.year, x.purchase_date.month)]
        m[0] += float(x.qty)
        m[1] += x.amount_paise
    keys = _keys(on)
    q = [monthly[k][0] if k in monthly else 0.0 for k in keys]
    a = [monthly[k][1] if k in monthly else 0.0 for k in keys]
    prices = [a[i] / q[i] for i in range(len(keys)) if q[i]]
    avg_q = (sum(q) / len(q)) or 1.0
    by_month: dict[int, list[float]] = defaultdict(list)
    for (_, mo), qty in zip(keys, q, strict=True):
        by_month[mo].append(qty)

    def season(mo: int) -> float:
        values = by_month.get(mo)
        return max(0.4, (sum(values) / len(values)) / avg_q) if values else 1.0

    qa, qb = _ols([q[i] / season(keys[i][1]) for i in range(len(keys))])
    recent = prices[-PRICE_MONTHS:]
    pa, pb = _ols(recent)
    last_price = prices[-1] if prices else 0.0
    out, total_q, total_a = [], 0.0, 0.0
    for i in range(months):
        y, mo = _shift(on.year, on.month, i)
        qty = max(0.0, (qa + qb * (len(keys) + i)) * season(mo))
        price = pa + pb * (len(recent) + i)
        price = min(last_price * 1.2, max(last_price * 0.85, price))
        out.append(
            {
                "month": f"{y}-{mo:02d}",
                "label": f"{MONTHS[mo - 1]} {str(y)[2:]}",
                "qty": round(qty, 3),
                "price_paise": round(price),
                "amount_paise": round(qty * price),
            }
        )
        total_q += qty
        total_a += qty * price
    last12_q = sum(q[-12:])
    last12_a = sum(a[-12:])
    return {
        "months": out,
        "qty": round(total_q, 3),
        "amount_paise": round(total_a),
        "avg_price_paise": round(total_a / total_q) if total_q else None,
        "last12": {"qty": round(last12_q, 3), "amount_paise": round(last12_a)},
        "history": [
            {
                "month": f"{y}-{mo:02d}",
                "label": f"{MONTHS[mo - 1]} {str(y)[2:]}",
                "amount_paise": round(v),
            }
            for (y, mo), v in zip(keys, a, strict=True)
        ],
    }


def _change(now: float, before: float) -> float | None:
    return round((now - before) / before * 100, 1) if before else None


def _plan_check(balance: Decimal | None, forecast_qty: float) -> str:
    """The prototype's "Plan check" sentence."""
    if not balance:
        return "No live BOQ - rely on forecast"
    if balance < Decimal(str(forecast_qty)) * Decimal("0.5"):
        return "Expect additional demand from new projects"
    return "BOQ balance covers most of the forecast"


def forecast(
    lines: list[PurchaseLine],
    *,
    category: str | None = None,
    boq: dict[tuple[str, str], Decimal] | None = None,
) -> dict[str, Any]:
    """`boq`: approved minus ordered on live projects per (category, unit); None when it
    cannot be known (no Material Master), and then the column stays null."""
    on = today()
    groups: dict[str, list[PurchaseLine]] = defaultdict(list)
    for x in lines:
        groups[x.category].append(x)
    cats = [category] if category else sorted(groups)
    rows = []
    for cat in cats:
        cat_lines = groups.get(cat, [])
        f = model(cat_lines, on)
        units: dict[str, int] = defaultdict(int)
        for x in cat_lines:
            units[x.uom] += 1
        uom = max(units, key=lambda u: units[u]) if units else None
        # Only the BOQ lines in the forecast's own unit: bags and tonnes cannot be added.
        balance = (
            None
            if boq is None or uom is None
            else boq.get((cat, uom.strip().lower()), Decimal("0.000"))
        )
        rows.append(
            {
                "category": cat,
                "uom": uom,
                "last12_qty": f["last12"]["qty"],
                "forecast_qty": f["qty"],
                "forecast_avg_price_paise": f["avg_price_paise"],
                "forecast_amount_paise": f["amount_paise"],
                "vs_last12_pct": _change(f["amount_paise"], f["last12"]["amount_paise"]),
                "live_boq_balance": None if balance is None else str(balance),
                "plan_check": None if boq is None else _plan_check(balance, f["qty"]),
                "_model": f,
            }
        )
    rows.sort(key=lambda r: -r["forecast_amount_paise"])
    months = [dict(m) for m in rows[0]["_model"]["months"]] if rows else []
    history = [dict(h) for h in rows[0]["_model"]["history"]] if rows else []
    for m in months:
        m["amount_paise"] = 0
    for h in history:
        h["amount_paise"] = 0
    for r in rows:
        for i, m in enumerate(r["_model"]["months"]):
            months[i]["amount_paise"] += m["amount_paise"]
        for i, h in enumerate(r["_model"]["history"]):
            history[i]["amount_paise"] += h["amount_paise"]
    total = sum(r["forecast_amount_paise"] for r in rows)
    last12 = sum(r["_model"]["last12"]["amount_paise"] for r in rows)
    one = rows[0] if category and rows else None
    if not category:
        for m in months:
            m.pop("qty", None)
            m.pop("price_paise", None)
    for r in rows:
        r.pop("_model")
    return {
        "model": "statistical: seasonality + quantity trend + price trend, last 24 months",
        "based_on_months": [h["month"] for h in history],
        "category": category,
        "kpis": {
            "forecast_12m_paise": total,
            "last_12m_paise": last12,
            "change_pct": _change(total, last12),
            "categories": len(rows) if not category else None,
            "forecast_qty": one["forecast_qty"] if one else None,
            "uom": one["uom"] if one else None,
            "forecast_avg_price_paise": one["forecast_avg_price_paise"] if one else None,
        },
        "history": history,
        "months": months,
        "by_category": rows,
    }
