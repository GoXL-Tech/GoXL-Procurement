"""What every project's money is doing (Projects & Budget): tender, approved CAPEX, what was
asked for, what is out for quotation, ordered, received, left, and what would be left once
everything already asked for is bought. And for one project, the same by material.

The plan is this module's own. What was asked for, ordered and received is read through
`ports.buying`, and a figure nobody records is null, never zero.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.money import to_paise
from app.core.principal import Principal
from app.modules.capex import money, ports
from app.modules.capex.opening import openings
from app.modules.capex.service import allocated, plans
from app.platform.projects.public import departments, listing, require_visible


def control(db: Session, actor: Principal) -> list[dict[str, Any]]:
    """One row per project this person sees."""
    plan_of = {p["project_id"]: p for p in plans(db, actor)}
    facts = ports.buying(db, actor, None)
    before = openings(db)
    out = []
    for project in listing(db, actor):
        pid = str(project.id)
        plan = plan_of.get(pid, {})
        bought = facts["projects"].get(pid, {}) if facts else {}
        asked = bought.get("asked_paise", 0) if facts and facts["asked_known"] else None
        received = bought.get("received_paise", 0) if facts and facts["received_known"] else None
        left = plan.get("remaining_paise")
        out.append(
            {
                "project_id": pid,
                "code": project.code,
                "name": project.name,
                "status": project.status,
                "tender_value_paise": plan.get("tender_value_paise"),
                "capex_budget_paise": plan.get("capex_budget_paise"),
                "asked_paise": asked,
                "at_rfq_paise": None if asked is None else bought.get("at_rfq_paise", 0),
                "committed_paise": plan.get("committed_paise"),
                "received_paise": (
                    None
                    if received is None
                    else received + before.get(pid, {}).get("received_paise", 0)
                ),
                "remaining_paise": left,
                "after_asked_paise": None if left is None or asked is None else left - asked,
            }
        )
    return out


def one_project(db: Session, actor: Principal, project_id: uuid.UUID) -> dict[str, Any]:
    """The same for one project, with every material of it and each department's BOQ value."""
    require_visible(db, actor, project_id)
    facts = ports.buying(db, actor, project_id)
    return {
        "project": next(r for r in control(db, actor) if r["project_id"] == str(project_id)),
        "items": None if facts is None else [_item(line) for line in facts["items"]],
        "departments": _departments(
            db,
            project_id,
            {
                line["item_code"]: line["capex_rate_paise"]
                for line in (facts["items"] if facts else ())
                if line["capex_rate_paise"] is not None
            },
        ),
    }


def _item(line: dict[str, Any]) -> dict[str, Any]:
    """`line` is what the other modules know of one material; here it is set against its
    budget. The warning is the most serious one only."""
    approved = Decimal(line["approved_qty"]) if line["approved_qty"] is not None else None
    ordered = Decimal(line["ordered_qty"])
    tender, capex, last = (line[k] for k in ("tender_rate_paise", "capex_rate_paise", "last_rate"))
    budget = None if approved is None or capex is None else to_paise(approved * capex)
    left = None if approved is None else approved - ordered
    spent = line["committed_paise"]
    checks = (
        ("over_budget", budget is not None and spent > budget),
        ("over_quantity", left is not None and left < 0),
        ("rate_above_tender", bool(last and tender and last > tender)),
        ("rate_above_budget", bool(last and capex and last > capex)),
        (
            "asked_above_left",
            left is not None and Decimal(line["asked_qty"]) > max(left, Decimal(0)),
        ),
    )
    return {
        **{k: line[k] for k in ("item_id", "item_code", "description", "uom")},
        "approved_qty": line["approved_qty"],
        "ordered_qty": str(ordered),
        "asked_qty": line["asked_qty"],
        "left_qty": None if left is None else str(left),
        "tender_rate_paise": tender,
        "capex_rate_paise": capex,
        "last_rate_paise": last,
        "margin_bp": None if not tender or capex is None else (tender - capex) * 10_000 // tender,
        "tender_value_paise": (
            None if approved is None or tender is None else to_paise(approved * tender)
        ),
        "capex_value_paise": budget,
        "committed_paise": spent,
        "remaining_paise": None if budget is None else budget - spent,
        "warning": next((name for name, wrong in checks if wrong), None),
    }


def _departments(db: Session, project_id: uuid.UUID, rates: dict[str, int]) -> list[dict[str, Any]]:
    """Each department's share of the budget beside what the BOQ gives it to buy: at the item's
    CAPEX rate where it has one (`rates`), and else at the tender rate less the saving."""
    plan = db.execute(
        text(
            "SELECT draft_id, target_saving_bp, capex_budget_paise FROM capex_plans"
            " WHERE project_id = :p"
        ),
        {"p": project_id},
    ).one_or_none()
    if plan is None:
        return []
    given = allocated(db, project_id, plan.capex_budget_paise)
    asked: dict[str, int] = defaultdict(int)
    for r in db.execute(
        text(
            "SELECT lower(coalesce(department, '')) AS name, item_code, quantity, value_paise"
            " FROM capex_boq_lines WHERE draft_id = :d"
        ),
        {"d": plan.draft_id},
    ):
        rate = rates.get(r.item_code)
        asked[r.name] += (
            money.after_saving_paise(int(r.value_paise), plan.target_saving_bp)
            if rate is None
            else money.line_value_paise(r.quantity, rate)
        )
    rows = [
        {
            "name": d.name,
            "allocation_paise": given[d.id],
            "boq_paise": asked.pop(d.name.lower(), 0),
        }
        for d in departments(db, project_id)
    ]
    rest = sum(asked.values())
    return [*rows, *([{"name": None, "allocation_paise": 0, "boq_paise": rest}] if rest else [])]
