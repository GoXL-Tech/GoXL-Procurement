"""Public interface of Reporting (every module may use it).

    CAPABILITY                               the licence this module needs
    PurchaseLine                             one purchase as the analysis reads it
    register_purchase_source(module, fn)     a module that records purchases (purchase
                                             orders) offers them; fn(db) -> PurchaseLine[]
    unregister_purchase_source(module)
    purchase_forecast(db, actor)             the 12-month forecast, as its screen shows it
    management_figures(db, actor)            the Analytics tab: savings, delivery, cycle time
    purchases(db, actor)                     every purchase on record, line by line (the
                                             caller has checked `reporting.view`)
    purchases_by_year(db, actor)             what was bought each year
    dashboard_charts(db, actor, ...)         the Dashboard's price, vendor and cycle charts
    vendor_performance(db, actor)            the vendor score report
    vendor_scores(db, actor)                 the overall score (0-100) per vendor id
    savings_by_project(db, actor)            saving against tender rates on live orders
                                             (the caller has checked the permission)

Past Data & Forecast reads previous years' imported purchases plus whatever is offered
here. It never reads another module's tables.
"""

from __future__ import annotations

from app.modules.reporting.dashboard_charts import dashboard_charts
from app.modules.reporting.history import (
    CAPABILITY,
    PurchaseLine,
    register_purchase_source,
    unregister_purchase_source,
)
from app.modules.reporting.insights import (
    management_figures,
    purchase_forecast,
    purchases,
    purchases_by_year,
    savings_by_project,
    vendor_performance,
    vendor_scores,
)

__all__ = [
    "CAPABILITY",
    "PurchaseLine",
    "dashboard_charts",
    "management_figures",
    "purchase_forecast",
    "purchases",
    "purchases_by_year",
    "register_purchase_source",
    "savings_by_project",
    "unregister_purchase_source",
    "vendor_performance",
    "vendor_scores",
]
