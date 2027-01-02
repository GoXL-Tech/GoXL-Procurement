"""What Reporting tells another module: its own screens' figures, for one person.

These are the functions behind the module's routes, so a figure read here is the figure on
the screen. The caller has checked `reporting.view` (the forecast) or
`reporting.reports.view` (the rest).
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.modules.reporting import live, reports
from app.modules.reporting.analysis import analysis
from app.modules.reporting.dashboard_charts import dashboard_charts
from app.modules.reporting.forecast import forecast


def purchase_forecast(db: Session, actor: Principal, category: str | None = None) -> dict[str, Any]:
    return forecast(live.every_line(db), category=category, boq=reports.boq_balance(db, actor))


def purchases_by_year(db: Session, actor: Principal) -> list[dict[str, Any]]:
    """What was bought each year, oldest first: imported history and this system's orders.
    Needs `reporting.view`, as the Past Data screen does."""
    found = analysis(live.every_line(db))["monthly_value_by_year"]
    return [
        {"year": year, "value_paise": sum(m or 0 for m in found[year])} for year in sorted(found)
    ]


def purchases(db: Session, actor: Principal) -> list[dict[str, Any]]:
    """Every purchase on record, imported or made here. Needs `reporting.view`."""
    return [
        {
            "date": x.purchase_date,
            "category": x.category,
            "description": x.description,
            "vendor": x.vendor,
            "project": x.project,
            "amount_paise": x.amount_paise,
        }
        for x in live.every_line(db)
    ]


def management_figures(
    db: Session, actor: Principal, *, project_id: uuid.UUID | None = None
) -> dict[str, Any]:
    """The Analytics tab: savings, delivery and cycle time on the projects in view."""
    return reports.analytics(db, actor, project_id)


def more_charts(db: Session, actor: Principal, project_id: uuid.UUID | None) -> dict[str, Any]:
    """What this system can also draw: the Dashboard's buying charts, and every purchase on
    record per category and, for someone who may see the past data, per year."""
    out = dashboard_charts(db, actor, project_id=project_id)
    out["past_by_category"] = reports.past_by_category(reports.book(db, actor, project_id))
    if project_id is None and "reporting.view" in actor.permissions:
        out["purchases_by_year"] = purchases_by_year(db, actor)
    return {name: rows for name, rows in out.items() if rows}


def vendor_performance(db: Session, actor: Principal) -> dict[str, Any]:
    return reports.report(db, actor, "vendor_performance")


def vendor_scores(db: Session, actor: Principal) -> dict[str, int]:
    """The overall score (out of 100) per vendor id, over the orders and quotes this person
    may see. A vendor with no order yet, or no score, is left out."""
    cards = reports.Book(db, actor, None).vendor_scores
    return {
        vid: int(c["score"]) for vid, c in cards.items() if c["orders"] and c["score"] is not None
    }


def savings_by_project(db: Session, actor: Principal) -> list[dict[str, Any]]:
    """Saving against tender rates on live orders, per project code; None where no order
    line has a tender rate."""
    return list(reports.analytics(db, actor)["savings_by_project"])
