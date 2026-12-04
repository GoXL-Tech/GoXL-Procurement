"""Public interface of Project & CAPEX Setup (every module may use it).

    CAPABILITY                     the licence this module needs
    plan(db, project_id)           a project's CAPEX plan and its allocations
    plan_or_none(db, project_id)   the same, or None where no plan was made

Projects & Budget and Department Views read these for the figures in rupees. A project
created by hand through `projects` has no plan, which is why `plan_or_none` exists.
"""

from __future__ import annotations

from app.modules.capex.service import CAPABILITY, plan, plan_or_none, plans

__all__ = ["CAPABILITY", "plan", "plan_or_none", "plans"]
