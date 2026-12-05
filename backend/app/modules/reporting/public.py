"""Public interface of Reporting (every module may use it).

    CAPABILITY                               the licence this module needs
    PurchaseLine                             one purchase as the analysis reads it
    register_purchase_source(module, fn)     a module that records purchases (purchase
                                             orders) offers them; fn(db) -> PurchaseLine[]
    unregister_purchase_source(module)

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

__all__ = [
    "CAPABILITY",
    "PurchaseLine",
    "register_purchase_source",
    "unregister_purchase_source",
]
