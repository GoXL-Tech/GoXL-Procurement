"""Public interface of Cost & Margin Control (every module may use it).

    CAPABILITY, RULES                     the licences these need
    boq_for(db, actor, project_id)        a project's lines with their planned cost and what
                                          each needs, or None when it has no BOQ
    with_boq(db, actor)                   the projects a person may see that have one
    check_purchase(db, ...)               the company's own rules this purchase would break

Reads only. A BOQ changes through this module's own screens, where somebody approves it.
"""

from __future__ import annotations

from app.modules.costing.rules import CAPABILITY as RULES
from app.modules.costing.rules import check_purchase
from app.modules.costing.service import CAPABILITY, boq_for, with_boq

__all__ = ["CAPABILITY", "RULES", "boq_for", "check_purchase", "with_boq"]
