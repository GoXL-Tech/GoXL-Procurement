"""The Project & CAPEX Setup wizard (screen 7, JM p.14-17).

Four steps that end in one act. Step 4 creates the project, its departments, its CAPEX
plan and every department's allocation **in one transaction**: a project that exists with
no budget, or a budget with no departments, is not a state anyone should have to clean up.

What this module owns is the *setting up*. The project itself belongs to `projects` and is
created through its public interface, never by writing its tables.

Money follows one documented rule, in `app.core.money` (BRG-Q2).
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core import phasing
from app.core.errors import Conflict, Forbidden, NotAvailable
from app.core.events import publish
from app.core.money import split
from app.core.principal import Principal
from app.modules.capex import money, ports
from app.platform.audit.public import record
from app.platform.organisations.public import release_rule
from app.platform.projects.public import (
    FULL_SHARE_BP,
    assign,
    set_departments,
    set_status,
)
from app.platform.projects.public import (
    create as create_project,
)
from app.platform.projects.public import (
    departments as project_departments,
)

MODULE = "capex"
CAPABILITY = "capex.setup"
BUSINESS_MODELS = ("epc", "civil_infrastructure", "manufacturing_capex", "other")
LINE_TYPES = ("material", "service")
MAX_LINES = 2000

_DRAFT_COLUMNS = (
    "id, business_model, code, name, client, contract_value_paise, duration_months,"
    " start_date, state, location, target_saving_bp, departments, project_id, created_at"
)
_LINE_COLUMNS = (
    "id, position, item_code, description, line_type, uom, category, department,"
    " driver_qty, factor, waste_bp, quantity, tender_rate_paise, value_paise"
)


# -- the quantity formulator (step 3) ---------------------------------------------------------


def formulate(
    *, driver_qty: Decimal | None, factor: Decimal | None, waste_bp: int, quantity: Decimal | None
) -> Decimal:
    """driver quantity times factor, plus waste — the "quantity formulator" of screenshot 07c.

    A line may instead carry a quantity somebody typed. One of the two must be there, and
    when both are, the formula wins and the typed number is ignored: the formula is the
    thing that can be explained later.
    """
    if driver_qty is not None and factor is not None:
        base = driver_qty * factor
    elif quantity is not None:
        base = quantity
    else:
        raise Conflict("a line needs a quantity, or a driver quantity and a factor")
    with_waste = base * (Decimal(10_000 + waste_bp) / Decimal(10_000))
    result = with_waste.quantize(Decimal("0.001"))
    if result <= 0:
        raise Conflict("a line's quantity works out to zero or less")
    return result


# -- drafts (step 1) --------------------------------------------------------------------------


def _draft_view(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "business_model": row.business_model,
        "code": row.code,
        "name": row.name,
        "client": row.client,
        "contract_value_paise": row.contract_value_paise,
        "duration_months": row.duration_months,
        "start_date": row.start_date.isoformat() if row.start_date else None,
        "state": row.state,
        "location": row.location,
        "target_saving_bp": row.target_saving_bp,
        "departments": row.departments,
        "project_id": str(row.project_id) if row.project_id else None,
        "created_at": row.created_at.isoformat(),
    }


def _draft_row(db: Session, draft_id: uuid.UUID) -> Any:
    row = db.execute(
        text(f"SELECT {_DRAFT_COLUMNS} FROM capex_setup_drafts WHERE id = :d"),  # noqa: S608
        {"d": draft_id},
    ).one_or_none()
    if row is None:
        raise NotAvailable()
    return row


def _open_draft(db: Session, draft_id: uuid.UUID) -> Any:
    row = _draft_row(db, draft_id)
    if row.project_id is not None:
        raise Conflict("this draft has already been used to create a project")
    return row


DRAFT_FIELDS = {
    "business_model",
    "code",
    "name",
    "client",
    "contract_value_paise",
    "duration_months",
    "start_date",
    "state",
    "location",
    "target_saving_bp",
}


def start_draft(db: Session, actor: Principal, fields: dict[str, Any]) -> dict[str, Any]:
    """Step 1. Everything is optional: a draft is unfinished by definition."""
    draft_id = uuid.uuid4()
    db.execute(
        text("INSERT INTO capex_setup_drafts (id, org_id, created_by) VALUES (:id, :o, :by)"),
        {"id": draft_id, "o": actor.org_id, "by": actor.user_id},
    )
    if fields:
        return update_draft(db, actor, draft_id, fields)
    return _draft_view(_draft_row(db, draft_id))


def update_draft(
    db: Session, actor: Principal, draft_id: uuid.UUID, fields: dict[str, Any]
) -> dict[str, Any]:
    _open_draft(db, draft_id)
    changes = {k: v for k, v in fields.items() if k in DRAFT_FIELDS and v is not None}
    if "business_model" in changes and changes["business_model"] not in BUSINESS_MODELS:
        raise Conflict(f"business model must be one of {list(BUSINESS_MODELS)}")
    if changes:
        sets = ", ".join(f"{k} = :{k}" for k in changes)
        sql = (
            "UPDATE capex_setup_drafts SET "  # noqa: S608 - keys from DRAFT_FIELDS
            f"{sets}"
            ", updated_at = now() WHERE id = :d"
        )
        db.execute(text(sql), {**changes, "d": draft_id})
    return _draft_view(_draft_row(db, draft_id))


def set_draft_departments(
    db: Session, actor: Principal, draft_id: uuid.UUID, departments: list[dict[str, Any]]
) -> dict[str, Any]:
    """Step 4's left half: tick the departments, name each head, set the CAPEX share."""
    _open_draft(db, draft_id)
    names = [str(d.get("name", "")).strip() for d in departments]
    if any(not n for n in names):
        raise Conflict("every department needs a name")
    if len(set(names)) != len(names):
        raise Conflict("two departments cannot share a name")
    shares = [int(d.get("capex_share_bp", 0)) for d in departments]
    if departments and sum(shares) != FULL_SHARE_BP:
        raise Conflict(f"CAPEX shares must total 100% (10000 basis points), not {sum(shares)}")
    rows = [
        {
            "name": name,
            "capex_share_bp": share,
            "head_user_id": str(d["head_user_id"]) if d.get("head_user_id") else None,
        }
        for d, name, share in zip(departments, names, shares, strict=True)
    ]
    db.execute(
        text(
            "UPDATE capex_setup_drafts SET departments = CAST(:d AS jsonb),"
            " updated_at = now() WHERE id = :id"
        ),
        {"d": json.dumps(rows), "id": draft_id},
    )
    return _draft_view(_draft_row(db, draft_id))


def get_draft(db: Session, draft_id: uuid.UUID) -> dict[str, Any]:
    view = _draft_view(_draft_row(db, draft_id))
    view["lines"] = lines(db, draft_id)
    view["totals"] = totals(db, draft_id)
    view["ready_departments"] = _ready_departments(view)
    view["calendar"], view["phasing"] = _calendar(db, view)
    return view


def _ready_departments(draft: dict[str, Any]) -> list[dict[str, Any]]:
    """A first split of the budget: by what each department has to buy in the BOQ, or the
    usual split of this kind of business while there is no BOQ."""
    value: dict[str, int] = defaultdict(int)
    for line in draft["lines"]:
        value[line["department"] or "Civil"] += line["value_paise"]
    usual = phasing.BY_MODEL[draft["business_model"] or "other"]
    parts = phasing.shares(value) or {k: v * 100 for k, v in usual.items()}
    return [{"name": k, "capex_share_bp": v} for k, v in parts.items()]


def _calendar(
    db: Session, draft: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """When each line is usually needed in a project of this length, the day its RFQ must go
    out, and the budget month by month. Empty until the start and the length are known."""
    if not draft["start_date"] or not draft["duration_months"]:
        return [], []
    org_id = db.scalar(text("SELECT app_current_org()"))
    buffer = release_rule(db, org_id).buffer_days or 0
    start = dt.date.fromisoformat(draft["start_date"])
    rows: list[dict[str, Any]] = []
    by_month: dict[str, int] = defaultdict(int)
    for line in draft["lines"]:
        about = phasing.guess(
            line["description"], line["category"], service=line["line_type"] == "service"
        )
        needed = phasing.needed_by(about.starts, start, draft["duration_months"])
        value = money.after_saving_paise(line["value_paise"], draft["target_saving_bp"])
        by_month[needed.strftime("%Y-%m")] += value
        rows.append(
            {
                "line_id": line["id"],
                "item_code": line["item_code"],
                "description": line["description"],
                "category": line["category"] or about.category,
                "needed_on_site": needed.isoformat(),
                "lead_time_days": about.lead_days,
                "release_rfq_by": (
                    needed - dt.timedelta(days=about.lead_days + buffer)
                ).isoformat(),
                "capex_value_paise": value,
            }
        )
    rows.sort(key=lambda r: str(r["release_rfq_by"]))
    return rows, [{"month": m, "capex_paise": by_month[m]} for m in sorted(by_month)]


def open_drafts(db: Session) -> list[dict[str, Any]]:
    sql = (
        "SELECT "  # noqa: S608 - a fixed column list
        f"{_DRAFT_COLUMNS}"
        " FROM capex_setup_drafts WHERE project_id IS NULL ORDER BY created_at DESC"
    )
    rows = db.execute(text(sql)).all()
    return [_draft_view(r) for r in rows]


# -- BOQ lines (steps 2 and 3) ----------------------------------------------------------------


def _line_view(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "position": row.position,
        "item_code": row.item_code,
        "description": row.description,
        "line_type": row.line_type,
        "uom": row.uom,
        "category": row.category,
        "department": row.department,
        "driver_qty": str(row.driver_qty) if row.driver_qty is not None else None,
        "factor": str(row.factor) if row.factor is not None else None,
        "waste_bp": row.waste_bp,
        "quantity": str(row.quantity),
        "tender_rate_paise": row.tender_rate_paise,
        "value_paise": row.value_paise,
    }


def lines(db: Session, draft_id: uuid.UUID) -> list[dict[str, Any]]:
    sql = (
        "SELECT "  # noqa: S608 - a fixed column list
        f"{_LINE_COLUMNS}"
        " FROM capex_boq_lines WHERE draft_id = :d ORDER BY position, created_at"
    )
    rows = db.execute(text(sql), {"d": draft_id}).all()
    return [_line_view(r) for r in rows]


def _decimal(value: Any, field: str) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise Conflict(f"{field} is not a number") from exc


def add_line(
    db: Session, actor: Principal, draft_id: uuid.UUID, line: dict[str, Any]
) -> dict[str, Any]:
    _open_draft(db, draft_id)
    count = db.scalar(
        text("SELECT count(*) FROM capex_boq_lines WHERE draft_id = :d"), {"d": draft_id}
    )
    if int(count or 0) >= MAX_LINES:
        raise Conflict(f"a BOQ holds at most {MAX_LINES} lines")
    return _insert_line(db, actor, draft_id, line, position=int(count or 0))


def change_line(
    db: Session, actor: Principal, draft_id: uuid.UUID, line_id: uuid.UUID, line: dict[str, Any]
) -> dict[str, Any]:
    """A line as it was corrected, in the same place of the list."""
    _open_draft(db, draft_id)
    position = db.scalar(
        text("SELECT position FROM capex_boq_lines WHERE id = :l AND draft_id = :d"),
        {"l": line_id, "d": draft_id},
    )
    if position is None:
        raise NotAvailable()
    remove_line(db, draft_id, line_id)
    return _insert_line(db, actor, draft_id, line, position=position, line_id=line_id)


def _insert_line(
    db: Session,
    actor: Principal,
    draft_id: uuid.UUID,
    line: dict[str, Any],
    *,
    position: int,
    line_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    description = str(line.get("description") or "").strip()
    if not description:
        raise Conflict("a line needs a description")
    uom = str(line.get("uom") or "").strip()
    if not uom:
        raise Conflict("a line needs a unit of measure")
    # What nobody said is read from the description; the screen lets a person correct it.
    said = line.get("line_type")
    about = phasing.guess(
        description, line.get("category"), service=None if said is None else said == "service"
    )
    line_type = str(said or ("service" if about.service else "material"))
    if line_type not in LINE_TYPES:
        raise Conflict(f"a line is {' or '.join(LINE_TYPES)}")
    waste_bp = int(line.get("waste_bp") or 0)
    if not 0 <= waste_bp <= 10_000:
        raise Conflict("waste is between 0% and 100%")
    driver = line.get("driver_qty")
    factor = line.get("factor")
    quantity = formulate(
        driver_qty=_decimal(driver, "driver_qty") if driver is not None else None,
        factor=_decimal(factor, "factor") if factor is not None else None,
        waste_bp=waste_bp,
        quantity=_decimal(line["quantity"], "quantity") if line.get("quantity") else None,
    )
    rate = int(line.get("tender_rate_paise") or 0)
    if rate < 0:
        raise Conflict("a rate cannot be negative")
    line_id = line_id or uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO capex_boq_lines (id, org_id, draft_id, position, item_code,"
            " description, line_type, uom, category, department, driver_qty, factor,"
            " waste_bp, quantity, tender_rate_paise, value_paise)"
            " VALUES (:id, :o, :d, :pos, :code, :desc, :type, :uom, :cat, :dept, :driver,"
            " :factor, :waste, :qty, :rate, :value)"
        ),
        {
            "id": line_id,
            "o": actor.org_id,
            "d": draft_id,
            "pos": position,
            "code": (line.get("item_code") or None),
            "desc": description,
            "type": line_type,
            "uom": uom,
            "cat": (line.get("category") or about.category),
            "dept": (line.get("department") or about.department),
            "driver": driver,
            "factor": factor,
            "waste": waste_bp,
            "qty": quantity,
            "rate": rate,
            "value": money.line_value_paise(quantity, rate),
        },
    )
    row = db.execute(
        text(f"SELECT {_LINE_COLUMNS} FROM capex_boq_lines WHERE id = :l"),  # noqa: S608
        {"l": line_id},
    ).one()
    return _line_view(row)


def remove_line(db: Session, draft_id: uuid.UUID, line_id: uuid.UUID) -> None:
    _open_draft(db, draft_id)
    gone = db.scalar(
        text("DELETE FROM capex_boq_lines WHERE id = :l AND draft_id = :d RETURNING id"),
        {"l": line_id, "d": draft_id},
    )
    if gone is None:
        raise NotAvailable()


def replace_lines(
    db: Session, actor: Principal, draft_id: uuid.UUID, rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Used by the BOQ import: every row is checked before anything is written."""
    _open_draft(db, draft_id)
    if len(rows) > MAX_LINES:
        raise Conflict(f"a BOQ holds at most {MAX_LINES} lines")
    db.execute(text("DELETE FROM capex_boq_lines WHERE draft_id = :d"), {"d": draft_id})
    for position, row in enumerate(rows):
        _insert_line(db, actor, draft_id, row, position=position)
    return lines(db, draft_id)


# -- the numbers (step 3) ---------------------------------------------------------------------


def totals(db: Session, draft_id: uuid.UUID) -> dict[str, Any]:
    """Tender value, CAPEX budget after the target saving, and the planned saving."""
    row = _draft_row(db, draft_id)
    tender = int(
        db.scalar(
            text("SELECT coalesce(sum(value_paise), 0) FROM capex_boq_lines WHERE draft_id = :d"),
            {"d": draft_id},
        )
        or 0
    )
    budget = money.after_saving_paise(tender, row.target_saving_bp)
    return {
        "tender_value_paise": tender,
        "target_saving_bp": row.target_saving_bp,
        "capex_budget_paise": budget,
        "planned_saving_paise": tender - budget,
        "lines": int(
            db.scalar(
                text("SELECT count(*) FROM capex_boq_lines WHERE draft_id = :d"),
                {"d": draft_id},
            )
            or 0
        ),
    }


# -- step 4: create everything at once ---------------------------------------------------------


def create_everything(
    db: Session,
    actor: Principal,
    draft_id: uuid.UUID,
    *,
    team: list[dict[str, Any]] | None = None,
    sites: list[str] | None = None,
) -> dict[str, Any]:
    """The project, its departments, its CAPEX plan and every allocation, together. And,
    where given, the people who will work on it and its stores.

    Each piece is made through the owning module's public interface, so nothing here
    writes a table it does not own. If any step refuses, the whole transaction rolls back
    and the draft is still a draft.
    """
    if team and "projects.team.manage" not in actor.permissions:
        raise Forbidden()
    draft = _open_draft(db, draft_id)
    missing = [f for f in ("code", "name", "business_model") if getattr(draft, f) is None]
    if missing:
        raise Conflict(f"the draft still needs {', '.join(missing)}")
    departments: list[dict[str, Any]] = list(draft.departments or [])
    if not departments:
        raise Conflict("a project is created with its departments; none has been set")
    boq = lines(db, draft_id)
    if not boq:
        raise Conflict("a CAPEX plan is created from a BOQ; no lines have been added")

    project = create_project(
        db,
        actor,
        code=draft.code,
        name=draft.name,
        business_model=draft.business_model,
        client=draft.client,
        contract_value_paise=draft.contract_value_paise,
        duration_months=draft.duration_months,
        start_date=draft.start_date,
        state=draft.state,
        location=draft.location,
    )
    set_departments(
        db,
        actor,
        project.id,
        [
            {
                "name": d["name"],
                "capex_share_bp": int(d["capex_share_bp"]),
                "head_user_id": uuid.UUID(d["head_user_id"]) if d.get("head_user_id") else None,
            }
            for d in departments
        ],
    )

    figures = totals(db, draft_id)
    plan_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO capex_plans (id, org_id, project_id, draft_id, tender_value_paise,"
            " target_saving_bp, capex_budget_paise, planned_saving_paise, created_by)"
            " VALUES (:id, :o, :p, :d, :tender, :saving, :budget, :planned, :by)"
        ),
        {
            "id": plan_id,
            "o": actor.org_id,
            "p": project.id,
            "d": draft_id,
            "tender": figures["tender_value_paise"],
            "saving": figures["target_saving_bp"],
            "budget": figures["capex_budget_paise"],
            "planned": figures["planned_saving_paise"],
            "by": actor.user_id,
        },
    )

    created = project_departments(db, project.id)
    by_name = {d.name: d for d in created}
    ordered = [by_name[d["name"]] for d in departments]
    amounts = split(figures["capex_budget_paise"], [d.capex_share_bp for d in ordered])
    for department, amount in zip(ordered, amounts, strict=True):
        db.execute(
            text(
                "INSERT INTO capex_allocations (id, org_id, plan_id, department_id, share_bp,"
                " amount_paise) VALUES (:id, :o, :plan, :dept, :share, :amount)"
            ),
            {
                "id": uuid.uuid4(),
                "o": actor.org_id,
                "plan": plan_id,
                "dept": department.id,
                "share": department.capex_share_bp,
                "amount": amount,
            },
        )

    set_status(db, actor, project.id, "active")
    for person in team or []:
        assign(db, actor, project_id=project.id, **person)
    if sites:
        ports.make_sites(db, actor, project.id, draft.business_model, sites)
    db.execute(
        text("UPDATE capex_setup_drafts SET project_id = :p, updated_at = now() WHERE id = :d"),
        {"p": project.id, "d": draft_id},
    )
    record(
        db,
        org_id=actor.org_id,
        action="capex.plan_created",
        actor_user_id=actor.user_id,
        subject_type="project",
        subject_id=str(project.id),
        data={
            "code": project.code,
            "tender_value_paise": figures["tender_value_paise"],
            "capex_budget_paise": figures["capex_budget_paise"],
            "departments": len(departments),
            "boq_lines": len(boq),
        },
    )
    publish(
        db,
        org_id=actor.org_id,
        module=MODULE,
        event_type="capex.plan_created",
        version=1,
        payload={
            "project_id": str(project.id),
            "plan_id": str(plan_id),
            "capex_budget_paise": figures["capex_budget_paise"],
        },
    )
    publish(
        db,
        org_id=actor.org_id,
        module=MODULE,
        event_type="capex.boq_confirmed",
        version=1,
        payload={
            "project_id": str(project.id),
            "draft_id": str(draft_id),
            "confirmed_by": str(actor.user_id),
            "lines": [_confirmed_line(row, figures["target_saving_bp"]) for row in boq],
        },
    )
    return plan(db, project.id)


def create_from_items(
    db: Session,
    actor: Principal,
    *,
    fields: dict[str, Any],
    departments: list[dict[str, Any]],
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    """The whole wizard in one go, for a module that already knows everything it asks: the
    project, its departments, its CAPEX plan and the items the Masters are told about. The
    caller has checked that the person may create projects."""
    draft_id = uuid.UUID(start_draft(db, actor, fields)["id"])
    set_draft_departments(db, actor, draft_id, departments)
    replace_lines(db, actor, draft_id, items)
    return create_everything(db, actor, draft_id)


def set_plan_value(
    db: Session, actor: Principal, project_id: uuid.UUID, tender_value_paise: int
) -> None:
    """An approved change of the BOQ changes what the project may spend: the plan, and every
    department's amount at the share it already has. A project without a plan is left alone."""
    row = db.execute(
        text(
            "SELECT id, tender_value_paise, target_saving_bp FROM capex_plans"
            " WHERE project_id = :p FOR UPDATE"
        ),
        {"p": project_id},
    ).one_or_none()
    if row is None or row.tender_value_paise == tender_value_paise:
        return
    budget = money.after_saving_paise(tender_value_paise, row.target_saving_bp)
    db.execute(
        text(
            "UPDATE capex_plans SET tender_value_paise = :t, capex_budget_paise = :b,"
            " planned_saving_paise = :s WHERE id = :id"
        ),
        {
            "t": tender_value_paise,
            "b": budget,
            "s": tender_value_paise - budget,
            "id": row.id,
        },
    )
    shares = db.execute(
        text(
            "SELECT id, share_bp FROM capex_allocations WHERE plan_id = :p"
            " ORDER BY share_bp DESC, id"
        ),
        {"p": row.id},
    ).all()
    for part, amount in zip(shares, split(budget, [s.share_bp for s in shares]), strict=True):
        db.execute(
            text("UPDATE capex_allocations SET amount_paise = :a WHERE id = :id"),
            {"a": amount, "id": part.id},
        )
    record(
        db,
        org_id=actor.org_id,
        action="capex.plan_value_changed",
        actor_user_id=actor.user_id,
        subject_type="project",
        subject_id=str(project_id),
        data={"before_paise": row.tender_value_paise, "after_paise": tender_value_paise},
    )


def _confirmed_line(row: dict[str, Any], saving_bp: int) -> dict[str, Any]:
    """One BOQ line as the Masters need it. Its CAPEX rate is the tender rate less the
    plan's target saving, the same arithmetic as the budget itself."""
    return {
        "line_ref": row["id"],
        "line_type": row["line_type"],
        "item_code": row["item_code"],
        "description": row["description"],
        "uom": row["uom"],
        "category": row["category"],
        "quantity": row["quantity"],
        "tender_rate_paise": row["tender_rate_paise"],
        "capex_rate_paise": money.after_saving_paise(row["tender_rate_paise"], saving_bp),
    }


def allocated(db: Session, project_id: uuid.UUID, budget_paise: int) -> dict[uuid.UUID, int]:
    """What each department may spend: the budget by the shares as they are **now**, so a
    share changed after the setup counts at once. The parts add up to the budget."""
    rows = sorted(project_departments(db, project_id), key=lambda d: (-d.capex_share_bp, d.name))
    amounts = split(budget_paise, [d.capex_share_bp for d in rows])
    return {d.id: amount for d, amount in zip(rows, amounts, strict=True)}


def plan(db: Session, project_id: uuid.UUID, actor: Principal | None = None) -> dict[str, Any]:
    """A project's CAPEX plan with every department's allocation — what Projects & Budget
    and Department Views need in rupees."""
    row = db.execute(
        text(
            "SELECT id, project_id, tender_value_paise, target_saving_bp, capex_budget_paise,"
            " planned_saving_paise, created_at FROM capex_plans WHERE project_id = :p"
        ),
        {"p": project_id},
    ).one_or_none()
    if row is None:
        raise NotAvailable()
    shares = {d.id: d.capex_share_bp for d in project_departments(db, project_id)}
    out = {
        "project_id": str(row.project_id),
        "tender_value_paise": row.tender_value_paise,
        "target_saving_bp": row.target_saving_bp,
        "capex_budget_paise": row.capex_budget_paise,
        "planned_saving_paise": row.planned_saving_paise,
        "created_at": row.created_at.isoformat(),
        "allocations": [
            {
                "department_id": str(dept),
                "share_bp": shares[dept],
                "amount_paise": amount,
            }
            for dept, amount in allocated(db, project_id, row.capex_budget_paise).items()
        ],
    }
    if actor is None:
        return out
    # Per department there is deliberately no committed figure: a purchase order carries
    # its project, not a department, and no module publishes the department behind one.
    return _with_committed([out], ports.committed(db, actor))[0]


def _with_committed(
    plan_rows: list[dict[str, Any]], committed: dict[str, Any] | None
) -> list[dict[str, Any]]:
    """Put what has been committed beside what was approved.

    `committed is None` means nobody records commitments for this company - no Purchase
    Orders, or not licensed - and then every figure here is `None` and `committed_known`
    is false. A project that simply has no orders yet gets a real zero, because that is a
    true statement about it. The difference matters on a budget bar: *nothing bought* and
    *nobody recording what is bought* must not look the same.
    """
    for row in plan_rows:
        row["committed_known"] = committed is not None
        entry = (committed or {}).get(str(row["project_id"]))
        capex = int(row["capex_budget_paise"])
        if committed is None:
            row["committed_paise"] = None
            row["orders"] = None
            row["remaining_paise"] = None
            row["capex_used_bp"] = None
            continue
        value = int(entry["committed_paise"]) if entry else 0
        row["committed_paise"] = value
        row["orders"] = int(entry["orders"]) if entry else 0
        row["remaining_paise"] = capex - value
        row["capex_used_bp"] = None if capex <= 0 else round(value * 10_000 / capex)
    return plan_rows


def plans(db: Session, actor: Principal | None = None) -> list[dict[str, Any]]:
    """Every project's plan in this company, for the Projects & Budget list.

    Without this the screen would ask for one project's plan at a time; a company with
    thirty projects would make thirty calls to draw one table.
    """
    rows = db.execute(
        text(
            "SELECT project_id, tender_value_paise, target_saving_bp, capex_budget_paise,"
            " planned_saving_paise, created_at FROM capex_plans ORDER BY created_at DESC"
        )
    ).all()
    out = [
        {
            "project_id": str(r.project_id),
            "tender_value_paise": r.tender_value_paise,
            "target_saving_bp": r.target_saving_bp,
            "capex_budget_paise": r.capex_budget_paise,
            "planned_saving_paise": r.planned_saving_paise,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]
    # Without an actor the caller is another module reading the plans themselves (the
    # Dashboard, Analytics & Reports), and it fetches commitment from its own source.
    return out if actor is None else _with_committed(out, ports.committed(db, actor))


def plan_or_none(db: Session, project_id: uuid.UUID) -> dict[str, Any] | None:
    try:
        return plan(db, project_id)
    except NotAvailable:
        return None


__all__ = [
    "BUSINESS_MODELS",
    "CAPABILITY",
    "LINE_TYPES",
    "MODULE",
    "add_line",
    "change_line",
    "create_everything",
    "formulate",
    "get_draft",
    "lines",
    "open_drafts",
    "plan",
    "plan_or_none",
    "plans",
    "remove_line",
    "replace_lines",
    "set_draft_departments",
    "start_draft",
    "totals",
    "update_draft",
]
