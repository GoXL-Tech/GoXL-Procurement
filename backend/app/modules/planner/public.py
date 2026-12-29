"""Public interface of the AI Procurement Planner (every module may use it).

    CAPABILITY                        the licence this module needs
    plan(db, actor, project_id)       a project's plan, its dates, counts and absences
    nudge(db, actor, plan_item_id)    tell the project's team that a row is due (the caller
                                      has checked `planner.notify`)
    register_project_lines(reader)    wiring: Material Master's project lines
    register_requisitions(reader)     wiring: what has already been asked for

Only `nudge` writes. The plan is kept through the module's own screen, and the two
readers are registered by the composition root because a company can plan what it must
buy without having bought Material Master or Requisitions.
"""

from __future__ import annotations

from app.modules.planner.ports import register_project_lines, register_requisitions
from app.modules.planner.service import CAPABILITY, nudge, plan

__all__ = ["CAPABILITY", "nudge", "plan", "register_project_lines", "register_requisitions"]
