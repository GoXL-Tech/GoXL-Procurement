"""Public interface of Market Rate Intelligence (every module may use it).

    CAPABILITY                       the licence this module needs
    overview(db, group=None)         latest index and movement of each followed material
    material(db, code, year=None)    one material's twelve months and its forecast

The figures are public official indices, the same for every company.
"""

from __future__ import annotations

from app.modules.market_rates.service import CAPABILITY, material, overview

__all__ = ["CAPABILITY", "material", "overview"]
