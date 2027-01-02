"""Public interface of Project & CAPEX Setup (every module may use it).

    CAPABILITY                       the licence this module needs
    plan(db, project_id, actor=None) a project's CAPEX plan and its allocations
    plan_or_none(db, project_id)     the same, or None where no plan was made
    plans(db, actor=None)            every project's plan, for a list or a roll-up
    tender_risk_counts(db)           per project: tender conditions by the risk a person set
    control(db, actor)               per project, from tender to what is left (the caller
                                     has checked `capex.view`)
    openings(db)                     per project: totals bought before this system was used
    create_from_items(db, actor, ..) a project, its plan and its items in one go
    set_plan_value(db, actor, ..)    an approved BOQ change moves the plan
    register_committed(reader)       wiring: who says what has been committed per project
    register_buying(reader)          wiring: who says what was asked for, ordered, received
    register_sites(maker)            wiring: who makes the stores of a new project

Projects & Budget and Department Views read these for the figures in rupees. A project
created by hand through `projects` has no plan, which is why `plan_or_none` exists.
`tender_risk_counts` is what the Dashboard and CEO Summary may say about tender risk: a
count of human judgements, never a computed score.

Pass `actor` to `plan` / `plans` to get **committed** beside approved CAPEX, from
Purchase Orders through the port the composition root wires. Without an actor the figures
are left out, which is what a roll-up with its own commitment source wants.
"""

from __future__ import annotations

from app.modules.capex.control import control
from app.modules.capex.opening import openings
from app.modules.capex.ports import register_buying, register_committed, register_sites
from app.modules.capex.service import (
    CAPABILITY,
    create_from_items,
    plan,
    plan_or_none,
    plans,
    set_plan_value,
)
from app.modules.capex.tender import risk_counts as tender_risk_counts

__all__ = [
    "CAPABILITY",
    "control",
    "create_from_items",
    "openings",
    "plan",
    "plan_or_none",
    "plans",
    "register_buying",
    "register_committed",
    "register_sites",
    "set_plan_value",
    "tender_risk_counts",
]
