"""Public interface of Inventory & Assets (every module may use it).

CAPABILITY                          the licence this module needs
stores_of(db, project_id)           the stores and sites of a project (id, name, kind)
"""

from __future__ import annotations

from app.modules.inventory.api import CAPABILITY
from app.modules.inventory.ports import StoreInfo, stores_of

__all__ = ["CAPABILITY", "StoreInfo", "stores_of"]
