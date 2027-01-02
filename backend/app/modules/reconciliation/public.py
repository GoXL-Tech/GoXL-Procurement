"""Public interface of Material Reconciliation (every module may use it).

    CAPABILITY                          the licence this module needs
    overview(db, actor, project_id)     each material: needed, ordered, received, used
    register_bought(reader)             wiring: what was ordered and received

Reads only. Progress and use are entered through this module's own screen.
"""

from __future__ import annotations

from app.modules.reconciliation.ports import Bought, register_bought
from app.modules.reconciliation.service import CAPABILITY, overview

__all__ = ["CAPABILITY", "Bought", "overview", "register_bought"]
