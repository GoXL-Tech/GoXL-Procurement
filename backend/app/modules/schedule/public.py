"""Public interface of Project Schedule (every module may use it).

    CAPABILITY                          the licence this module needs
    view(db, actor, project_id)         a project's schedule with its plans and progress
    register_items(reader)              wiring: a project's items when it has no BOQ
    register_buying_dates(writer)       wiring: the procurement plan that follows the dates

Reads only. A schedule changes through this module's own screen.
"""

from __future__ import annotations

from app.modules.schedule.ports import register_buying_dates, register_items
from app.modules.schedule.service import CAPABILITY, view

__all__ = ["CAPABILITY", "register_buying_dates", "register_items", "view"]
