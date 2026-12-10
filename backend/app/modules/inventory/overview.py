"""Overview tab and Reports tab of Inventory & Assets (prototype `Inv.summary`, `report`).

Everything is limited to what the person may see (their projects, or their own stores).
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.modules.inventory import access, assets, demand, reusable, stock
from app.platform.projects.public import get as get_project

REPORTS = {
    "stock": "Stock report - item-wise",
    "low": "Low stock & reorder list",
    "ledger": "Stock movement ledger",
    "assets": "Asset register with depreciation",
    "depsch": "Depreciation by year & project",
    "reuse": "Reusable material register",
    "guard": "Over-procurement check (open requisitions vs stock)",
}


def _in(project_id: uuid.UUID | None, row: dict[str, Any]) -> bool:
    return project_id is None or row["project_id"] == project_id


def summary(
    db: Session, principal: Principal, project_id: uuid.UUID | None = None
) -> dict[str, Any]:
    on = assets.today()
    fy = assets.fy_of(on)
    st = [x for x in stock.list_items(db, principal) if _in(project_id, x)]
    ast = [x for x in assets.list_assets(db, principal) if _in(project_id, x)]
    ru = [x for x in reusable.list_lots(db, principal) if _in(project_id, x)]
    live = [a for a in ast if a["status"] != "disposed"]
    low = [s for s in st if s["status"] in ("low", "out_of_stock")]
    allowed = access.visible_store_ids(db, principal)
    since = on - timedelta(days=30)
    moves = db.execute(
        text(
            "SELECT i.store_id, s.project_id FROM inventory_stock_moves m JOIN"
            " inventory_stock_items i ON i.id = m.stock_item_id JOIN inventory_stores s"
            " ON s.id = i.store_id WHERE m.moved_on > :d"
        ),
        {"d": since},
    ).all()
    recent = sum(
        1
        for m in moves
        if (allowed is None or m.store_id in allowed)
        and (project_id is None or m.project_id == project_id)
    )
    guard = demand.over_procurement(db, principal, project_id)
    by_project: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for s in st:
        by_project[s["project_code"]]["stock_value_paise"] += s["value_paise"]
    for a in live:
        by_project[a["project_code"]]["asset_cost_paise"] += a["cost_paise"]
        by_project[a["project_code"]]["asset_book_value_paise"] += a["book_value_paise"]
    return {
        "financial_year": assets.fy_label(fy),
        "kpis": {
            "stock_value_paise": sum(s["value_paise"] for s in st),
            "store_lines": len(st),
            "low_or_out_of_stock": len(low),
            "assets_gross_paise": sum(a["cost_paise"] for a in live),
            "assets_accumulated_paise": sum(a["accumulated_paise"] for a in live),
            "assets_book_value_paise": sum(a["book_value_paise"] for a in live),
            "depreciation_this_fy_paise": sum(a["this_fy_paise"] for a in ast),
            "reusable_book_value_paise": sum(r["book_value_paise"] for r in ru),
            "reusable_cost_paise": sum(r["gross_paise"] for r in ru),
            "reusable_lots": len(ru),
            "idle_or_under_repair_assets": sum(
                1 for a in live if a["status"] in ("idle", "under_repair")
            ),
            # None when no source of open requisitions is registered ("not available").
            "possible_over_procurement": None if guard is None else len(guard),
            "stock_movements_30d": recent,
        },
        "by_project": [{"project_code": k, **dict(v)} for k, v in sorted(by_project.items())],
        "depreciation_outlook": depreciation_by_year(db, principal, project_id),
        "needs_attention": sorted(low, key=lambda s: s["status"] != "out_of_stock")[:6],
        "policies": assets.policies()["by_business_model"],
    }


def depreciation_by_year(
    db: Session, principal: Principal, project_id: uuid.UUID | None = None
) -> dict[str, Any]:
    """The prototype's "Depreciation by year & project": last year to four years ahead."""
    on = assets.today()
    fy = assets.fy_of(on)
    years = [fy - 1 + i for i in range(6)]
    rows: dict[uuid.UUID, list[float]] = {}
    projects: dict[uuid.UUID, Any] = {}
    for a in assets.list_assets(db, principal, project_id=project_id, status="in_service"):
        pid = a["project_id"]
        if pid not in projects:
            projects[pid] = get_project(db, pid)
        p = projects[pid]
        t = assets.terms(a, p.business_model if p else None)
        line = rows.setdefault(pid, [0.0] * len(years))
        for i, y in enumerate(years):
            line[i] += assets.fy_charge(a, t, y)
    out = []
    for pid, line in rows.items():
        p = projects[pid]
        policy = assets.policy_for(p.business_model if p else None)
        out.append(
            {
                "project_code": p.code if p else None,
                "policy": f"{policy.name} - {policy.method}",
                "by_year_paise": [round(v) for v in line],
            }
        )
    return {
        "years": [assets.fy_label(y) for y in years],
        "rows": sorted(out, key=lambda r: r["project_code"] or ""),
    }


def report(
    db: Session, principal: Principal, kind: str, project_id: uuid.UUID | None = None
) -> dict[str, Any]:
    on = assets.today()
    title = REPORTS[kind]
    if kind == "stock":
        rows = [x for x in stock.list_items(db, principal) if _in(project_id, x)]
        for x in rows:
            last = x["last_moved_on"]
            x["days_since_move"] = (on - last).days if last else None
        return {
            "title": title,
            "rows": sorted(rows, key=lambda x: (x["project_code"] or "", x["item_code"])),
        }
    if kind == "low":
        out = []
        for x in stock.list_items(db, principal):
            if not _in(project_id, x) or x["status"] not in ("low", "out_of_stock"):
                continue
            short = max(Decimal(0), Decimal(x["min_qty"]) * 2 - Decimal(x["qty"]))
            out.append(
                {
                    **x,
                    "shortfall_qty": str(short),
                    "reorder_value_paise": int(
                        (short * x["rate_paise"]).to_integral_value(ROUND_HALF_UP)
                    ),
                }
            )
        return {"title": title, "rows": sorted(out, key=lambda r: -r["reorder_value_paise"])}
    if kind == "ledger":
        rows = stock.ledger(db, principal, limit=300)
        return {"title": title, "rows": [r for r in rows if _in(project_id, r)]}
    if kind == "assets":
        return {"title": title, "rows": assets.list_assets(db, principal, project_id=project_id)}
    if kind == "depsch":
        return {"title": title, **depreciation_by_year(db, principal, project_id)}
    if kind == "reuse":
        return {"title": title, "rows": reusable.list_lots(db, principal, project_id=project_id)}
    rows_or_none = demand.over_procurement(db, principal, project_id)
    if rows_or_none is None:
        return {
            "title": title,
            "rows": None,
            "note": "Needs the open requisitions from Material Requisitions; not offered yet.",
        }
    return {"title": title, "rows": rows_or_none}
