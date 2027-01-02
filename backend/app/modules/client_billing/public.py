"""Public interface of Work Done & Client Billing (every module may use it).

    CAPABILITY                          the licence this module needs
    overview(db, actor, project_id)     work done, its cost and profit, and every bill
    register_ordered(reader)            wiring: what has been ordered on a project

Reads only. Work and bills are entered through this module's own screen.
"""

from __future__ import annotations

from app.modules.client_billing.ports import register_ordered
from app.modules.client_billing.service import CAPABILITY, overview

__all__ = ["CAPABILITY", "overview", "register_ordered"]
