"""Raising a requisition, and what happens to it afterwards.

A requisition is the start of the buying flow: someone on a project asks for a material,
the company's approval ladder decides, and once approved it can go to RFQ. This module
owns the request itself and nothing else. The approval is `workflow`'s, the material and
its approved quantity are Material Master's, and the project and its departments are
`projects`'. Each is asked through its public interface; none of their tables is touched.

Two rules from the founder's screen (JM p.21-22) are enforced here:

- **The value picks the chain.** The estimated value is stored on the row when it is
  submitted and the approval engine bands on that, so a later price change cannot move an
  in-flight request to a different ladder.
- **Approved quantity is checked.** A material on a project has an approved quantity; what
  is already ordered counts against it. Asking for more than is left is refused, because
  extra quantity needs a scope change, not a requisition.

- **The stock guard** (BR-202, BR-203). When Inventory & Assets says the project already
  holds enough of the item, the raiser must say why the company should buy anyway. How
  hard that bites is the company's own setting: `warn` records the reason and lets the
  requisition through, `block` refuses it without one, and a guard that is off checks
  nothing. Stock belongs to Inventory & Assets, which a company buys separately, so it is
  asked through `stock.py`'s door; where there is nobody to ask, the guard stays silent
  rather than inventing an empty store.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, Forbidden, NotAvailable
from app.core.events import publish
from app.core.principal import Principal
from app.modules.materials.public import approved_left, get_item, project_items, quantities
from app.modules.requisitions.progress import progress
from app.modules.requisitions.stock import OnHand, on_hand, stores_for
from app.platform.access.public import limited_to
from app.platform.audit.public import record
from app.platform.organisations.public import stock_guard
from app.platform.projects.public import (
    department,
    departments,
    projects_of,
    require_visible,
    sees_every_project,
    visible,
)
from app.platform.workflow.public import InvalidRequest, for_subject, start, withdraw

MODULE = "requisitions"
CAPABILITY = "requisitions.core"
LADDER = "requisition"
SUBJECT = "requisition"
KINDS = ("material", "service", "small_store")
PRIORITIES = ("critical", "urgent", "normal")
OPEN_STATUSES = ("pending_approval", "clarification")
VIEW_ALL = "requisitions.view_all"

_COLUMNS = (
    "id, number, project_id, department_id, kind, item_id, project_line_id, description,"
    " uom, quantity, required_by, location, priority, estimated_rate_paise,"
    " estimated_value_paise, specification, remarks, status, approval_request_id,"
    " decided_at, raised_by, created_at, updated_at, sac_code, scope, stock_on_hand,"
    " stock_justification, package_id, store_id"
)


class NotFound(NotAvailable):
    """A requisition this person may not see reports 404, never 403, so the requisitions
    of a project they are not on cannot be probed."""


@dataclass(frozen=True)
class QuantityCheck:
    approved: Decimal | None
    committed: Decimal
    left: Decimal | None


def _view(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "number": row.number,
        "project_id": str(row.project_id),
        "department_id": str(row.department_id) if row.department_id else None,
        "kind": row.kind,
        "item_id": str(row.item_id) if row.item_id else None,
        "project_line_id": str(row.project_line_id) if row.project_line_id else None,
        "description": row.description,
        "uom": row.uom,
        "quantity": str(row.quantity),
        "required_by": row.required_by.isoformat(),
        "location": row.location,
        "store_id": str(row.store_id) if row.store_id else None,
        "priority": row.priority,
        "estimated_rate_paise": row.estimated_rate_paise,
        "estimated_value_paise": row.estimated_value_paise,
        "specification": row.specification,
        "remarks": row.remarks,
        "sac_code": row.sac_code,
        "scope": row.scope,
        "status": row.status,
        "approval_request_id": str(row.approval_request_id) if row.approval_request_id else None,
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "raised_by": str(row.raised_by),
        "created_at": row.created_at.isoformat(),
        # A reading taken when the requisition was raised, not a running figure, and null
        # where the guard did not run at all. See migration req_0003.
        "stock_on_hand": str(row.stock_on_hand) if row.stock_on_hand is not None else None,
        "stock_justification": row.stock_justification,
        # The first of the requisitions raised on the same form; None for one on its own.
        "package_id": str(row.package_id) if row.package_id else None,
    }


# -- reading ----------------------------------------------------------------------------------


def _row(db: Session, requisition_id: uuid.UUID) -> Any:
    row = db.execute(
        text(f"SELECT {_COLUMNS} FROM requisitions WHERE id = :r"),  # noqa: S608
        {"r": requisition_id},
    ).one_or_none()
    if row is None:
        raise NotFound()
    return row


def _together(db: Session, row: Any) -> list[Any]:
    """This requisition and those raised with it on one form, in the order they were written."""
    if row.package_id is None:
        return [row]
    sql = f"SELECT {_COLUMNS} FROM requisitions WHERE package_id = :p ORDER BY number"  # noqa: S608
    return list(db.execute(text(sql), {"p": row.package_id}).all())


def for_order(db: Session, requisition_id: uuid.UUID) -> dict[str, Any]:
    """What a purchase order needs from the requisition behind the RFQ: which item was
    asked for, so the order line names it and Aarya's goods receipt can move stock.

    No `actor`, for the same reason as `rfq.public.for_order`: the caller is the relay
    handler that raises the PO on final approval, and no person is in that transaction.
    """
    row = _row(db, requisition_id)
    return {
        "id": str(row.id),
        "kind": row.kind,
        "item_id": str(row.item_id) if row.item_id else None,
        "project_line_id": str(row.project_line_id) if row.project_line_id else None,
        "description": row.description,
        "uom": row.uom,
        "required_by": row.required_by,
        "location": row.location,
        "sac_code": row.sac_code,  # a service's code and scope, for its service order
        "scope": row.scope,
    }


def approved_left_for(db: Session, requisition_id: uuid.UUID) -> Decimal | None:
    """How much of the approved project quantity is still free for this requisition's
    material. None: no limit (a service, a small-store item, or no approved quantity)."""
    row = _row(db, requisition_id)
    if row.kind != "material" or not row.project_line_id:
        return None
    return approved_left(db, uuid.UUID(str(row.project_line_id)))


def sees_all(db: Session, actor: Principal) -> bool:
    """Who sees every requisition of the company.

    This module's own permission decides, not the projects module's: `requisitions.view_all`
    is what procurement, finance and the CEO are given. Someone who may already see every
    project is included, because refusing them the requisitions of a project they can open
    would be a distinction without a difference.
    """
    return VIEW_ALL in actor.permissions or sees_every_project(db, actor)


def _require_may_see(db: Session, actor: Principal, project_id: uuid.UUID) -> None:
    """404, never 403: the requisitions of a project you are not on must not be probeable."""
    if sees_all(db, actor):
        return
    if not visible(db, actor, project_id):
        raise NotFound()


def _department_limit(
    db: Session, actor: Principal, where: list[str], params: dict[str, Any]
) -> None:
    """Someone limited to certain departments sees only their requisitions, and their own."""
    only = limited_to(db, actor, "department")
    if only is not None:
        where.append("(department_id = ANY(CAST(:depts AS uuid[])) OR raised_by = :self)")
        params["depts"] = [str(d) for d in only]
        params["self"] = actor.user_id


def get(db: Session, actor: Principal, requisition_id: uuid.UUID) -> dict[str, Any]:
    row = _row(db, requisition_id)
    _require_may_see(db, actor, row.project_id)
    only = limited_to(db, actor, "department")
    if only is not None and row.department_id not in only and row.raised_by != actor.user_id:
        raise NotFound()
    view = _view(row)
    # One approval for the whole form, kept under its first requisition.
    view["approval"] = live_approval(db, row.package_id or requisition_id)
    view["steps"] = progress(db, actor, [requisition_id]).get(str(requisition_id), [])
    view["package"] = [
        {
            "id": str(r.id),
            "number": r.number,
            "description": r.description,
            "quantity": str(r.quantity),
            "uom": r.uom,
            "estimated_value_paise": r.estimated_value_paise,
            "status": r.status,
        }
        for r in (_together(db, row) if row.package_id else [])
    ]
    return view


def live_approval(db: Session, requisition_id: uuid.UUID) -> dict[str, Any] | None:
    """The approval as the engine has it right now.

    The stored status is moved by the relay when a decision is delivered, and the relay is
    run by a worker that does not exist yet, so the screen reads the engine directly and is
    never out of date while that remains true.
    """
    request = for_subject(
        db, owner_module=MODULE, subject_type=SUBJECT, subject_id=str(requisition_id)
    )
    if request is None:
        return None
    return dict(request)


def listing(
    db: Session,
    actor: Principal,
    *,
    project_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    status: str | None = None,
    mine: bool = False,
    kind: str | None = None,
    priority: str | None = None,
    search: str | None = None,
    urgent_first: bool = False,
) -> list[dict[str, Any]]:
    """Department Views opens one department and shows its requisitions, which is why
    `department_id` is here."""
    where = ["TRUE"]
    params: dict[str, Any] = {}
    if not sees_all(db, actor):
        # Which projects this person is on is the projects module's business, not a table
        # this one may read.
        mine_ids = [str(p) for p in projects_of(db, actor.user_id)]
        if not mine_ids:
            return []
        where.append("project_id = ANY(CAST(:ids AS uuid[]))")
        params["ids"] = mine_ids
    if project_id is not None:
        where.append("project_id = :p")
        params["p"] = project_id
    _department_limit(db, actor, where, params)
    if department_id is not None:
        where.append("department_id = :dept")
        params["dept"] = department_id
    if status is not None:
        where.append("status = :s")
        params["s"] = status
    if mine:
        where.append("raised_by = :me")
        params["me"] = actor.user_id
    if kind is not None:
        where.append("kind = :kind")
        params["kind"] = kind
    if priority is not None:
        where.append("priority = :priority")
        params["priority"] = priority
    if (search or "").strip():
        # Plain words, not a pattern: % and _ mean themselves.
        where.append("position(lower(:q) IN lower(number || ' ' || description)) > 0")
        params["q"] = str(search).strip()
    first = (
        "CASE WHEN status NOT IN ('draft', 'pending_approval', 'clarification', 'approved')"
        " THEN 3 WHEN priority = 'critical' THEN 0 WHEN priority = 'urgent' THEN 1 ELSE 2 END,"
        if urgent_first
        else ""
    )
    sql = (
        f"SELECT {_COLUMNS} FROM requisitions WHERE {' AND '.join(where)}"  # noqa: S608
        f" ORDER BY {first} created_at DESC"
    )
    return [_view(r) for r in db.execute(text(sql), params).all()]


def with_stage(db: Session, actor: Principal, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each requisition with the last step it has reached since it was approved."""
    steps = progress(db, actor, [uuid.UUID(r["id"]) for r in rows if r["status"] == "approved"])
    return [{**r, "stage": next(reversed(steps.get(r["id"], [])), None)} for r in rows]


def stores(db: Session, actor: Principal, project_id: uuid.UUID) -> list[dict[str, Any]]:
    require_visible(db, actor, project_id)
    return [{"id": str(i), "name": n} for i, n in stores_for(db, actor, project_id).items()]


def small_items(db: Session, actor: Principal) -> list[dict[str, Any]]:
    """Small items asked for before, each once with its last unit and rate, so that the next
    form can be filled by choosing one."""
    seen: dict[str, dict[str, Any]] = {}
    for r in listing(db, actor, kind="small_store"):  # newest first
        seen.setdefault(
            r["description"].strip().lower(),
            {k: r[k] for k in ("description", "uom", "estimated_rate_paise")},
        )
    return sorted(seen.values(), key=lambda r: r["description"].lower())


def before_asking(
    db: Session, actor: Principal, project_id: uuid.UUID, item_id: uuid.UUID
) -> dict[str, Any]:
    """What to know while a material is being asked for: how much of the approved quantity is
    left, and what stores hold here and elsewhere."""
    require_visible(db, actor, project_id)
    line = _line_for_item(db, actor, project_id, item_id)
    check = quantity_left(db, line)
    item = get_item(db, item_id)
    held = on_hand(db, actor, str(item["item_code"]), project_id)  # told even with no guard
    return {
        "uom": item["uom"],
        "approved": str(check.approved) if check.approved is not None else None,
        "left": str(check.left) if check.left is not None else None,
        "on_hand": str(held.own_qty) if held else None,
        "spare_elsewhere": str(held.spare_elsewhere) if held else None,
    }


def summary(
    db: Session, actor: Principal, *, project_id: uuid.UUID | None = None
) -> dict[str, Any]:
    """Requisition counts and values, per project and per department.

    This is what Department Views and Projects & Budget can show **today**. The rest of
    those screens - a department's CAPEX allocation, what is committed against it, and
    expected deliveries - is computed from `capex`, purchase orders and goods receipts,
    none of which exists. Those figures are left out rather than shown as zero, because a
    zero would read as "nothing committed" when the truth is "nobody has built it".
    """
    where = ["TRUE"]
    params: dict[str, Any] = {}
    if not sees_all(db, actor):
        mine_ids = [str(p) for p in projects_of(db, actor.user_id)]
        if not mine_ids:
            return {"projects": [], "departments": []}
        where.append("project_id = ANY(CAST(:ids AS uuid[]))")
        params["ids"] = mine_ids
    if project_id is not None:
        where.append("project_id = :p")
        params["p"] = project_id
    _department_limit(db, actor, where, params)
    clause = " AND ".join(where)
    totals = (
        "count(*) AS raised,"
        " count(*) FILTER (WHERE status IN ('pending_approval', 'clarification'))"
        "   AS awaiting_approval,"
        " count(*) FILTER (WHERE status = 'approved') AS approved,"
        " count(*) FILTER (WHERE status = 'rejected') AS rejected,"
        " coalesce(sum(estimated_value_paise), 0) AS value_paise,"
        " coalesce(sum(estimated_value_paise) FILTER (WHERE status = 'approved'), 0)"
        "   AS approved_value_paise"
    )
    # The column list and the conditions are module constants; only bound values vary.
    project_sql = (
        f"SELECT project_id, {totals} FROM requisitions"  # noqa: S608
        f" WHERE {clause} GROUP BY project_id"
    )
    department_sql = (
        f"SELECT project_id, department_id, {totals} FROM requisitions"  # noqa: S608
        f" WHERE {clause} GROUP BY project_id, department_id"
    )
    by_project = db.execute(text(project_sql), params).all()
    by_department = db.execute(text(department_sql), params).all()

    def shape(row: Any, *, with_department: bool) -> dict[str, Any]:
        out = {
            "project_id": str(row.project_id),
            "raised": row.raised,
            "awaiting_approval": row.awaiting_approval,
            "approved": row.approved,
            "rejected": row.rejected,
            "value_paise": int(row.value_paise),
            "approved_value_paise": int(row.approved_value_paise),
        }
        if with_department:
            out["department_id"] = str(row.department_id) if row.department_id else None
        return out

    return {
        "projects": [shape(r, with_department=False) for r in by_project],
        "departments": [shape(r, with_department=True) for r in by_department],
    }


# -- the approved-quantity check --------------------------------------------------------------


def _line_for_item(
    db: Session, actor: Principal, project_id: uuid.UUID, item_id: uuid.UUID
) -> dict[str, Any]:
    for line in project_items(db, actor, project_id):
        if line["item_id"] == str(item_id):
            return line
    raise Conflict("that material is not on this project; add it to the project first")


def quantity_left(db: Session, line: dict[str, Any]) -> QuantityCheck:
    """How much of a project's approved quantity is still free.

    What is already ordered, less what was cancelled, counts against the approved quantity.
    Requisitions that are only raised do not: nothing is committed until an order exists.
    """
    approved = Decimal(line["approved_qty"]) if line["approved_qty"] is not None else None
    totals = quantities(db, uuid.UUID(line["id"]))
    committed = Decimal(totals["ordered"]) - Decimal(totals["cancelled"])
    left = None if approved is None else approved - committed
    return QuantityCheck(approved, committed, left)


# -- writing ----------------------------------------------------------------------------------


def _stock_check(
    db: Session, actor: Principal, project_id: uuid.UUID, item_code: str | None
) -> tuple[OnHand | None, str | None]:
    """What Inventory & Assets holds of this item for this project, and how hard this
    company's guard bites (BR-202, BR-203).

    `(None, guard)` when there is nothing to check against: the request names no catalogue
    item (a service or a small-store line), or nobody keeps stock for this company. The
    guard never fires on silence - a company without Inventory & Assets must be able to
    raise a requisition, and an unanswered question is not an empty store.
    """
    guard = stock_guard(db, actor.org_id)
    if guard is None or item_code is None:
        return None, guard
    return on_hand(db, actor, item_code, project_id), guard


def _check_department(db: Session, project_id: uuid.UUID, department_id: uuid.UUID | None) -> None:
    if department_id is None:
        return
    found = department(db, department_id)
    if found is None or found.project_id != project_id:
        raise Conflict("that department does not belong to this project")


def _number(db: Session, org_id: uuid.UUID, project_code: str) -> str:
    kind = project_code.upper().split("-")[0]  # REQ-EPC-0046, as in the prototype
    prefix = "REQ-" + ("".join(c for c in kind if c.isalnum())[:8] or "GEN")
    number = db.scalar(text("SELECT requisitions_next_number(:o, :p)"), {"o": org_id, "p": prefix})
    assert isinstance(number, str)
    return number


def create(
    db: Session,
    actor: Principal,
    *,
    project_id: uuid.UUID,
    kind: str,
    quantity: Decimal,
    required_by: dt.date,
    department_id: uuid.UUID | None = None,
    item_id: uuid.UUID | None = None,
    description: str | None = None,
    uom: str | None = None,
    location: str | None = None,
    store_id: uuid.UUID | None = None,
    priority: str = "normal",
    estimated_rate_paise: int | None = None,
    specification: str | None = None,
    remarks: str | None = None,
    sac_code: str | None = None,
    scope: str | None = None,
    stock_justification: str | None = None,
) -> dict[str, Any]:
    """Raise a requisition as a draft. Nothing is approved until it is submitted."""
    if kind not in KINDS:
        raise Conflict(f"kind must be one of {list(KINDS)}")
    if priority not in PRIORITIES:
        raise Conflict(f"priority must be one of {list(PRIORITIES)}")
    if quantity <= 0:
        raise Conflict("quantity must be more than zero")
    project = require_visible(db, actor, project_id)
    _check_department(db, project_id, department_id)
    only = limited_to(db, actor, "department")
    if only is not None and department_id not in only:
        raise Conflict("choose one of your own departments")

    if store_id is not None:
        name = stores_for(db, actor, project_id).get(store_id)
        if name is None:
            raise Conflict("choose an open store of this project")
        location = location or name

    project_line_id: uuid.UUID | None = None
    item_code: str | None = None
    rate = estimated_rate_paise
    if kind == "material":
        if item_id is None:
            raise Conflict("a material requisition names a material")
        line = _line_for_item(db, actor, project_id, item_id)
        project_line_id = uuid.UUID(line["id"])
        item = get_item(db, item_id)
        item_code = str(item["item_code"])
        description = description or item["description"]
        uom = uom or item["uom"]
        if rate is None:
            rate = line["capex_rate_paise"] or line["tender_rate_paise"]
        check = quantity_left(db, line)
        if check.left is not None and quantity > check.left:
            raise Conflict(
                f"only {check.left} {uom} of the approved {check.approved} is left on this"
                " project; extra quantity needs a scope change, not a requisition"
            )
    elif kind == "service":
        # A service requisition asks for work, and its form is its own: a description, an
        # SAC code and the scope (JM p.22). It names no catalogue item on purpose - see
        # the migration for why Service Master is not a dependency of this module.
        if not description:
            raise Conflict("a service requisition needs a work description")
        if not uom:
            raise Conflict("a service requisition needs a unit of measure, for example 'job'")
        if item_id is not None:
            raise Conflict("a service requisition does not name a material")
    else:
        if not description:
            raise Conflict("a small-store requisition needs a description")
        if not uom:
            raise Conflict("a small-store requisition needs a unit of measure")
    if kind != "service" and (sac_code or scope):
        raise Conflict("an SAC code and a scope belong to a service requisition")

    held, guard = _stock_check(db, actor, project_id, item_code)
    covered = held is not None and held.own_qty >= quantity
    if (
        held is not None
        and covered
        and guard == "block"
        and not (stock_justification or "").strip()
    ):
        raise Conflict(
            f"this project already holds {held.own_qty} {held.uom or uom} of"
            f" {description}; say why it must be bought anyway, or draw it from stock"
        )

    value = int(Decimal(rate or 0) * quantity)
    requisition_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO requisitions (id, org_id, number, project_id, department_id, kind,"
            " item_id, project_line_id, description, uom, quantity, required_by, location,"
            " priority, estimated_rate_paise, estimated_value_paise, specification, remarks,"
            " sac_code, scope, raised_by, stock_on_hand, stock_justification, store_id)"
            " VALUES (:id, :org, :no, :p, :dept, :kind, :item, :line, :desc, :uom,"
            " :qty, :req_by, :loc, :prio, :rate, :value, :spec, :rem, :sac, :scope, :by,"
            " :on_hand, :why, :store)"
        ),
        {
            "id": requisition_id,
            "org": actor.org_id,
            "no": _number(db, actor.org_id, project.code),
            "p": project_id,
            "dept": department_id,
            "kind": kind,
            "item": item_id,
            "line": project_line_id,
            "desc": description,
            "uom": uom,
            "qty": quantity,
            "req_by": required_by,
            "loc": location,
            "store": store_id,
            "prio": priority,
            "rate": rate,
            "value": value,
            "spec": specification,
            "rem": remarks,
            "sac": sac_code,
            "scope": scope,
            "by": actor.user_id,
            "on_hand": held.own_qty if held is not None else None,
            "why": (stock_justification or "").strip() or None,
        },
    )
    record(
        db,
        org_id=actor.org_id,
        action="requisitions.created",
        actor_user_id=actor.user_id,
        subject_type=SUBJECT,
        subject_id=str(requisition_id),
        data={
            "ref": _row(db, requisition_id).number,
            "note": f"{description[:120]}: {quantity.normalize():f} {uom}, {priority}",
            "project_id": str(project_id),
            "kind": kind,
            "value_paise": value,
        },
    )
    view = _view(_row(db, requisition_id))
    view["stock"] = _stock_view(held, guard, covered, item_code)
    return view


MAX_TOGETHER = 50


def create_package(
    db: Session, actor: Principal, lines: list[dict[str, Any]], **common: Any
) -> list[dict[str, Any]]:
    """Several items asked for on one form: one requisition each, approved as one.

    The approvers see one request worth the whole form, so a large purchase cannot be cut
    into small ones to stay under a limit. Nothing is written if one of them is refused.
    """
    if not 2 <= len(lines) <= MAX_TOGETHER:
        raise Conflict(f"a form holds 2 to {MAX_TOGETHER} items")
    named = [line["item_id"] for line in lines if line.get("item_id")]
    if len(named) != len(set(named)):
        raise Conflict("the same material is there twice; put its whole quantity on one line")
    made = []
    for at, line in enumerate(lines, 1):
        try:
            made.append(create(db, actor, **common, **line))
        except Conflict as exc:
            raise Conflict(f"item {at}: {exc}") from exc
    db.execute(
        text("UPDATE requisitions SET package_id = :first WHERE id = ANY(CAST(:ids AS uuid[]))"),
        {"first": made[0]["id"], "ids": [m["id"] for m in made]},
    )
    return [{**m, "package_id": made[0]["id"]} for m in made]


def _stock_view(
    held: OnHand | None, guard: str | None, covered: bool, item_code: str | None
) -> dict[str, Any]:
    """What the screen says about stock after a requisition is raised.

    `checked: False` is deliberate and is not the same as "nothing in stock": it says the
    guard did not run, and why, so the screen can tell the raiser instead of implying the
    store is empty.
    """
    if held is None:
        return {
            "checked": False,
            "reason": (
                "the stock guard is off for this company"
                if guard is None
                else (
                    "this request names no stocked item"
                    if item_code is None
                    else "nobody keeps stock of this item for this company"
                )
            ),
        }
    return {
        "checked": True,
        "guard": guard,
        "on_hand": str(held.own_qty),
        "spare_elsewhere": str(held.spare_elsewhere),
        "uom": held.uom,
        "covers_the_need": covered,
        # BR-203: a reason is asked for whenever stock covers the need. Under `warn` the
        # requisition is still raised; under `block` it was refused before reaching here.
        "justification_required": covered,
    }


def attachable(db: Session, actor: Principal, requisition_id: uuid.UUID) -> dict[str, Any]:
    """A requisition whose papers the raiser may still change.

    Once it is with the approvers, the drawings it is being judged on stay as they are; the
    raiser takes it back or answers a clarification first.
    """
    row = _row(db, requisition_id)
    _require_may_see(db, actor, row.project_id)
    _own_or_refuse(actor, row)
    if row.status not in ("draft", "clarification"):
        raise Conflict(f"a requisition that is {row.status} cannot have its attachments changed")
    return _view(row)


def _own_or_refuse(actor: Principal, row: Any) -> None:
    if row.raised_by != actor.user_id:
        raise Forbidden("only the person who raised a requisition can change it")


def submit(db: Session, actor: Principal, requisition_id: uuid.UUID) -> dict[str, Any]:
    """Send it for approval, with everything raised on the same form. Their stored value
    picks the band, and the raiser's own role is skipped by the engine."""
    row = _row(db, requisition_id)
    _require_may_see(db, actor, row.project_id)
    _own_or_refuse(actor, row)
    if row.status not in ("draft", "clarification"):
        raise Conflict(f"a requisition that is {row.status} cannot be submitted")
    rows = _together(db, row)
    first, value = rows[0], sum(r.estimated_value_paise for r in rows)
    more = f" and {len(rows) - 1} more" if len(rows) > 1 else ""
    try:
        request = start(
            db,
            actor,
            ladder=LADDER,
            owner_module=MODULE,
            subject_type=SUBJECT,
            subject_id=str(first.package_id or first.id),
            amount_paise=value,
            project_id=row.project_id,
            title=f"{first.number} — {first.description}{more}",
        )
    except InvalidRequest as exc:
        raise Conflict(str(exc)) from exc
    request_id = uuid.UUID(str(request["id"]))
    decided = str(request.get("status")) in ("approved", "rejected")
    status = str(request["status"]) if decided else "pending_approval"
    db.execute(
        text(
            "UPDATE requisitions SET status = :s, approval_request_id = :a,"
            " decided_at = CASE WHEN :decided THEN now() ELSE NULL END, updated_at = now()"
            " WHERE id = ANY(CAST(:ids AS uuid[]))"
        ),
        {"s": status, "a": request_id, "decided": decided, "ids": [str(r.id) for r in rows]},
    )
    for each in rows:
        _sent(db, actor, each, request_id)
    return _view(_row(db, requisition_id))


def _sent(db: Session, actor: Principal, row: Any, request_id: uuid.UUID) -> None:
    record(
        db,
        org_id=actor.org_id,
        action="requisitions.submitted",
        actor_user_id=actor.user_id,
        subject_type=SUBJECT,
        subject_id=str(row.id),
        data={
            "ref": row.number,
            "note": "Sent for approval",
            "approval_request_id": str(request_id),
            "value_paise": row.estimated_value_paise,
        },
    )
    publish(
        db,
        org_id=actor.org_id,
        module=MODULE,
        event_type="requisitions.submitted",
        version=1,
        payload={
            "requisition_id": str(row.id),
            "number": row.number,
            "project_id": str(row.project_id),
            "value_paise": row.estimated_value_paise,
        },
    )


def withdraw_requisition(
    db: Session, actor: Principal, requisition_id: uuid.UUID, *, reason: str | None = None
) -> dict[str, Any]:
    row = _row(db, requisition_id)
    _require_may_see(db, actor, row.project_id)
    _own_or_refuse(actor, row)
    if row.status not in OPEN_STATUSES and row.status != "draft":
        raise Conflict(f"a requisition that is {row.status} cannot be withdrawn")
    if row.approval_request_id is not None and row.status in OPEN_STATUSES:
        try:
            withdraw(db, actor, row.approval_request_id, reason=reason)
        except InvalidRequest as exc:
            raise Conflict(str(exc)) from exc
    for each in _together(db, row):  # what was asked for together is taken back together
        db.execute(
            text("UPDATE requisitions SET status = 'withdrawn', updated_at = now() WHERE id = :r"),
            {"r": each.id},
        )
        record(
            db,
            org_id=actor.org_id,
            action="requisitions.withdrawn",
            actor_user_id=actor.user_id,
            subject_type=SUBJECT,
            subject_id=str(each.id),
            data={"reason": reason},
        )
    return _view(_row(db, requisition_id))


# -- what the approval engine tells us --------------------------------------------------------

_OUTCOME_STATUS = {
    "approved": "approved",
    "rejected": "rejected",
    "clarification_requested": "clarification",
    "withdrawn": "withdrawn",
}


def apply_decision(db: Session, *, request_id: uuid.UUID, outcome: str) -> bool:
    """Move the requisition that started this approval. Called by the relay handler, and
    safe to call twice: a decision already applied changes nothing."""
    status = _OUTCOME_STATUS.get(outcome)
    if status is None:
        return False
    moved = db.scalar(
        text(
            "UPDATE requisitions SET status = :s, decided_at = now(), updated_at = now()"
            " WHERE approval_request_id = :a AND status IS DISTINCT FROM :s"
            " RETURNING id"
        ),
        {"s": status, "a": request_id},
    )
    return moved is not None


def department_names(db: Session, project_id: uuid.UUID) -> dict[str, str]:
    return {str(d.id): d.name for d in departments(db, project_id)}
