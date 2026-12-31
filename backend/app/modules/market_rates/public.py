"""Public interface of Market Rate Intelligence (every module may use it).

    CAPABILITY                       the licence this module needs
    overview(db, group=None)         latest index and movement of each followed material
    material(db, code, year=None)    one material's twelve months and its forecast
    material_forecast(db, code, by=) expected prices by month or for the next year
    rate_of(db, item_id, rate)       a linked material's rupee market rate today, or None

The benchmark panels (`benchmarks.py`) read other modules' figures through readers the
composition root registers; nothing else needs to call them.

The index figures are public and the same for every company; `rate_of` uses the caller's own
company's links.
"""

from __future__ import annotations

from app.modules.market_rates.links import rate_of
from app.modules.market_rates.service import CAPABILITY, material, material_forecast, overview

__all__ = ["CAPABILITY", "material", "material_forecast", "overview", "rate_of"]
