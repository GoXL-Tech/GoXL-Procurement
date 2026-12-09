"""Public interface of Project & CAPEX Setup (every module may use it).

    CAPABILITY                       the licence this module needs
    plan(db, project_id)             a project's CAPEX plan and its allocations
    plan_or_none(db, project_id)     the same, or None where no plan was made
    plans(db)                        every project's plan, for a list or a roll-up
    tender_risk_counts(db)           per project: tender conditions by the risk a person set

Projects & Budget and Department Views read these for the figures in rupees. A project
created by hand through `projects` has no plan, which is why `plan_or_none` exists.
`tender_risk_counts` is what the Dashboard and CEO Summary may say about tender risk: a
count of human judgements, never a computed score.
"""

from __future__ import annotations

from app.modules.capex.service import CAPABILITY, plan, plan_or_none, plans
from app.modules.capex.tender import risk_counts as tender_risk_counts

__all__ = ["CAPABILITY", "plan", "plan_or_none", "plans", "tender_risk_counts"]
