"""Public interface of Reporting (every module may use it).

    CAPABILITY                               the licence this module needs
    PurchaseLine                             one purchase as the analysis reads it
    register_purchase_source(module, fn)     a module that records purchases (purchase
                                             orders) offers them; fn(db) -> PurchaseLine[]
    unregister_purchase_source(module)
    purchase_forecast(db, actor)             the 12-month forecast, as its screen shows it
    vendor_performance(db, actor)            the vendor score report
    savings_by_project(db, actor)            saving against tender rates on live orders
                                             (the caller has checked the permission)

Past Data & Forecast reads previous years' imported purchases plus whatever is offered
here. It never reads another module's tables.
"""

from __future__ import annotations

from app.modules.reporting.history import (
    CAPABILITY,
    PurchaseLine,
    register_purchase_source,
    unregister_purchase_source,
)
from app.modules.reporting.insights import (
    purchase_forecast,
    savings_by_project,
    vendor_performance,
)

__all__ = [
    "CAPABILITY",
    "PurchaseLine",
    "purchase_forecast",
    "register_purchase_source",
    "savings_by_project",
    "unregister_purchase_source",
    "vendor_performance",
]
