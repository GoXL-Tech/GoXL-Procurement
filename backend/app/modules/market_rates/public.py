"""Public interface of Market Rate Intelligence (every module may use it).

    CAPABILITY                       the licence this module needs
    overview(db, group=None)         latest index and movement of each followed material
    material(db, code, year=None)    one material's twelve months and its forecast

The benchmark panels (`benchmarks.py`) read other modules' figures through readers the
composition root registers; nothing else needs to call them.

The figures are public official indices, the same for every company.
"""

from __future__ import annotations

from app.modules.market_rates.service import CAPABILITY, material, overview

__all__ = ["CAPABILITY", "material", "overview"]
