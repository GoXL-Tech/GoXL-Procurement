"""The procurement plan: what has to be bought, and the day the RFQ must go out.

The screen (6) answers one question for a project: *what must I start buying now so that
it reaches site in time?* Three facts per material answer it - how much, the day it is
needed on site, and how long the vendor takes - and everything else on the screen is
arithmetic on those three.

**The arithmetic, and where each rule comes from.**

- *Release the RFQ by* = needed on site - lead time - the company's buffer. The buffer is
  the company's own, set by its Super Admin (**BRG-C3**, answered 11 Dec 2026). Where no
  buffer has been set the date is the plain subtraction and says so, which is what the
  register records as the behaviour until somebody decides.
- *Delay at risk* = how late the material would be if the RFQ went out today:
  `(today + lead time) - needed on site`, never less than zero. The reference prototype
  adds a further 21 days for the sourcing itself. That is **not copied**: nothing in this
  system records how long sourcing takes, and 21 days invented here would read as this
  company's own measurement. It is the same gap the Dashboard names as `cycle_time`.
- *Liquidated-damage exposure* = **BR-207**: 0.5% of the project's contract value per week
  of delay, capped at 5%. A project with no contract value recorded has no exposure
  figure - not a zero.

**What is deliberately not here.** No AI. The screen is called the AI Procurement Planner
and the reference draws an "AI suggestion" column and a "Run AI scan" button; with no
provider approved (**D24**) there is nothing to suggest with, and a sentence invented here
would be this module pretending to advise. What the scan actually does - find the rows
whose date has passed and tell engineering - is arithmetic, so it is done and labelled
`deterministic`, and the AI column is named in `not_available` until a provider answers.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core import phasing
from app.core.errors import Conflict, NotAvailable
from app.core.money import to_paise
from app.core.principal import Principal
from app.modules.planner import ports
from app.platform.audit.public import record
from app.platform.notifications.public import notify_many
from app.platform.organisations.public import release_rule
from app.platform.projects.public import department, members, require_visible
from app.platform.projects.public import get as project_info
from app.platform.projects.public import listing as projects

MODULE = "planner"
CAPABILITY = "planner.schedule"
METHOD = "deterministic"
VIEW_ALL = "planner.view_all"

# BR-207: liquidated damages run at half a percent of the contract value for every week
# of delay and stop at five percent.
LD_PER_WEEK_BP = 50
LD_CAP_BP = 500
BP = Decimal(10_000)

# A requisition in one of these came to nothing: nobody is buying the material on it.
DEAD_REQUISITIONS = ("rejected", "withdrawn")

_COLUMNS = (
    "id, project_id, department_id, project_line_id, item_id, item_code, description, uom,"
    " quantity, needed_on_site, lead_time_days, lead_time_source, note, added_by, added_at,"
    " updated_by, updated_at"
)

ABSENT: dict[str, str] = {
    "ai_suggestion": (
        "What to do about a row, in words. The reference prototype writes one per item;"
        " with no AI provider approved (D24) there is nothing to write it with, and a"
        " sentence invented here would be this module giving commercial advice of its"
        " own. The dates and the exposure beside it are arithmetic and are shown."
    ),
    "sourcing_time": (
        "How long this company takes to turn a released RFQ into an order. Nothing"
        " records it, so the delay figure here is what the lead time alone costs; the"
        " reference prototype adds a flat 21 days for sourcing, which would be a"
        " measurement this company has never made."
    ),
    "vendor_lead_time": (
        "A lead time the vendor supplied. The founder's answer to BRG-C1 is that the"
        " vendor fills it in and that the system predicts one later; a vendor can quote"
        " `delivery_days` only once an RFQ exists, which is after this screen's moment."
        " Until then every lead time here was typed in by a person, and each row says"
        " which it was."
    ),
    "central_consolidation": (
        "Buying one material for several projects in a single order. The list of all"
        " projects shows where the same material is needed twice; whose budget pays and"
        " whose date counts is a rule the company has not decided yet."
    ),
}


def _view(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "department_id": str(row.department_id) if row.department_id else None,
        "project_line_id": str(row.project_line_id),
        "item_id": str(row.item_id),
        "item_code": row.item_code,
        "description": row.description,
        "uom": row.uom,
        "quantity": str(row.quantity),
        "needed_on_site": row.needed_on_site.isoformat(),
        "lead_time_days": row.lead_time_days,
        # 'entered' or 'vendor': who said how long it takes (BRG-C1).
        "lead_time_source": row.lead_time_source,
        "note": row.note,
        "added_by": str(row.added_by),
        "added_at": row.added_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }


class NotFound(NotAvailable):
    """A plan row this person may not see reports 404, never 403."""


def _row(db: Session, item_id: uuid.UUID) -> Any:
    row = db.execute(
        text(f"SELECT {_COLUMNS} FROM procurement_plan_items WHERE id = :i"),  # noqa: S608
        {"i": item_id},
    ).one_or_none()
    if row is None:
        raise NotFound()
    return row


def _mine(db: Session, actor: Principal, item_id: uuid.UUID) -> Any:
    row = _row(db, item_id)
    require_visible(db, actor, uuid.UUID(str(row.project_id)))
    return row


# -- the dates ---------------------------------------------------------------------------


def _release_by(
    needed_on_site: dt.date, lead_time_days: int, buffer_days: int | None
) -> tuple[dt.date, str]:
    """The day the RFQ has to go out, and which rule produced it."""
    days = lead_time_days + (buffer_days or 0)
    rule = "company" if buffer_days is not None else "plain"
    return needed_on_site - dt.timedelta(days=days), rule


def _exposure_paise(delay_days: int, contract_value_paise: int | None) -> int | None:
    """BR-207. `None` where the project has no contract value recorded - the exposure is
    a share of that value, and a share of nothing is not zero, it is unknown."""
    if contract_value_paise is None:
        return None
    weeks = Decimal(delay_days) / Decimal(7)
    share_bp = min(Decimal(LD_CAP_BP), weeks * LD_PER_WEEK_BP)
    return to_paise(Decimal(contract_value_paise) * share_bp / BP)


def _status(release_by: dt.date, today: dt.date, due_soon_days: int | None) -> str:
    if release_by < today:
        return "overdue"
    if due_soon_days is not None and (release_by - today).days <= due_soon_days:
        return "due_soon"
    return "upcoming"


def _requisitioned(db: Session, actor: Principal, project_id: uuid.UUID) -> set[str] | None:
    """The materials somebody has already asked for on this project, or None when nobody
    records requisitions - in which case no row is marked, because *not asked for* and
    *nobody is recording what is asked for* are different statements.

    A rejected or withdrawn requisition does not count: nothing will be bought on it, so
    the row has to go back to being chased."""
    rows = ports.requisitions(db, actor, project_id)
    if rows is None:
        return None
    return {
        str(r["item_id"]) for r in rows if r.get("item_id") and r["status"] not in DEAD_REQUISITIONS
    }


def plan(db: Session, actor: Principal, project_id: uuid.UUID) -> dict[str, Any]:
    """One project's plan, with every date worked out and every count the screen shows."""
    project = require_visible(db, actor, project_id)
    rule = release_rule(db, actor.org_id)
    today = dt.date.today()
    raised = _requisitioned(db, actor, project_id)
    info = project_info(db, project_id)
    contract_value = info.contract_value_paise if info else None

    rows = db.execute(
        text(
            f"SELECT {_COLUMNS} FROM procurement_plan_items"  # noqa: S608 - fixed columns
            " WHERE project_id = :p ORDER BY needed_on_site, item_code"
        ),
        {"p": project_id},
    ).all()
    nudges = _nudges(db, [r.id for r in rows])

    items = []
    for row in rows:
        view = _view(row)
        release_by, used = _release_by(row.needed_on_site, row.lead_time_days, rule.buffer_days)
        delay = max(0, (today + dt.timedelta(days=row.lead_time_days) - row.needed_on_site).days)
        already = None if raised is None else str(row.item_id) in raised
        view |= {
            "release_rfq_by": release_by.isoformat(),
            "release_rule": used,
            "days_to_release": (release_by - today).days,
            "requisition_raised": already,
            # A row somebody has acted on is not chased, whatever its dates say.
            "status": (
                "requisition_raised" if already else _status(release_by, today, rule.due_soon_days)
            ),
            "delay_days": delay,
            "ld_exposure_paise": _exposure_paise(delay, contract_value),
            "last_nudge": nudges.get(str(row.id)),
        }
        items.append(view)

    return {
        "project": {
            "id": str(project_id),
            "code": project.code,
            "name": project.name,
            "contract_value_paise": contract_value,
        },
        "method": METHOD,
        "generated_at": dt.datetime.now(dt.UTC).isoformat(),
        "rule": {
            "buffer_days": rule.buffer_days,
            "due_soon_days": rule.due_soon_days,
            # Both are the company's own (BRG-C3). Null means it has not set one, and the
            # screen says which rule produced each date rather than implying a decision.
            "set_by_company": rule.buffer_days is not None,
        },
        "counts": _counts(items, contract_value),
        "items": items,
        "not_available": absences(
            "ai_suggestion",
            "sourcing_time",
            *(
                ("vendor_lead_time",)
                if any(i["lead_time_source"] == "entered" for i in items)
                else ()
            ),
            "central_consolidation",
        ),
    }


def _counts(items: list[dict[str, Any]], contract_value: int | None) -> dict[str, Any]:
    """The four boxes at the top of the screen."""
    live = [i for i in items if i["status"] != "requisition_raised"]
    exposures = [i["ld_exposure_paise"] for i in live if i["ld_exposure_paise"] is not None]
    return {
        "items_in_plan": len(items),
        "overdue_to_procure": sum(1 for i in live if i["status"] == "overdue"),
        "due_soon": sum(1 for i in live if i["status"] == "due_soon"),
        "requisition_raised": sum(1 for i in items if i["status"] == "requisition_raised"),
        "worst_delay_days": max((i["delay_days"] for i in live), default=0),
        # The exposure of the rows nobody has acted on yet, added up. Null where the
        # project has no contract value: the cap is a share of it (BR-207).
        "ld_exposure_paise": None if contract_value is None else sum(exposures),
    }


def absences(*keys: str) -> list[dict[str, str]]:
    return [{"id": key, "reason": ABSENT[key]} for key in keys]


def _nudges(db: Session, item_ids: list[uuid.UUID]) -> dict[str, dict[str, Any]]:
    """The most recent nudge per row, for the Notification log."""
    if not item_ids:
        return {}
    rows = db.execute(
        text(
            "SELECT DISTINCT ON (plan_item_id) plan_item_id, message, recipients, sent_by,"
            " sent_at FROM procurement_plan_nudges WHERE plan_item_id = ANY(:ids)"
            " ORDER BY plan_item_id, sent_at DESC"
        ),
        {"ids": item_ids},
    ).all()
    return {
        str(r.plan_item_id): {
            "message": r.message,
            "recipients": r.recipients,
            "sent_by": str(r.sent_by),
            "sent_at": r.sent_at.isoformat(),
        }
        for r in rows
    }


# -- keeping the plan ----------------------------------------------------------------------


def _line(
    db: Session, actor: Principal, project_id: uuid.UUID, line_id: uuid.UUID
) -> dict[str, Any]:
    """The Material Master line this row is for, so the plan names a real material."""
    lines = ports.project_lines(db, actor, project_id)
    if lines is None:
        raise Conflict(
            "this company does not have Material Master, so a plan row cannot name one of"
            " its project materials"
        )
    found = next((line for line in lines if str(line["id"]) == str(line_id)), None)
    if found is None:
        raise Conflict("that material is not on this project")
    return found


def _check_department(db: Session, project_id: uuid.UUID, department_id: uuid.UUID | None) -> None:
    if department_id is None:
        return
    found = department(db, department_id)
    if found is None or str(found.project_id) != str(project_id):
        raise Conflict("that department does not belong to this project")


def add(
    db: Session,
    actor: Principal,
    *,
    project_id: uuid.UUID,
    project_line_id: uuid.UUID,
    quantity: Decimal,
    needed_on_site: dt.date,
    lead_time_days: int,
    note: str | None = None,
    department_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Put one material on the plan. The description and unit are copied now, so a later
    edit in Material Master does not rewrite a plan somebody worked to."""
    require_visible(db, actor, project_id)
    if quantity <= 0:
        raise Conflict("a planned quantity is more than zero")
    if lead_time_days < 0:
        raise Conflict("a lead time is a number of days, not a negative one")
    line = _line(db, actor, project_id, project_line_id)
    _check_department(db, project_id, department_id)

    item_id = uuid.uuid4()
    try:
        db.execute(
            text(
                "INSERT INTO procurement_plan_items (id, org_id, project_id, project_line_id,"
                " item_id, item_code, description, uom, quantity, needed_on_site,"
                " lead_time_days, note, department_id, added_by, updated_by)"
                " VALUES (:id, :org, :p, :line, :item, :code, :desc, :uom, :qty, :needed,"
                " :lead, :note, :dept, :by, :by)"
            ),
            {
                "id": item_id,
                "org": actor.org_id,
                "p": project_id,
                "line": project_line_id,
                "item": line["item_id"],
                "code": line["item_code"],
                "desc": line["description"],
                "uom": line["uom"],
                "qty": quantity,
                "needed": needed_on_site,
                "lead": lead_time_days,
                "note": (note or "").strip() or None,
                "dept": department_id,
                "by": actor.user_id,
            },
        )
        db.flush()
    except Exception as exc:  # the unique constraint: one row per material per project
        if "uq_plan_line" not in str(exc):
            raise
        raise Conflict(
            "this material is already on the plan for this project; change that row"
            " rather than adding a second one"
        ) from exc

    record(
        db,
        org_id=actor.org_id,
        action="planner.item_added",
        actor_user_id=actor.user_id,
        subject_type="plan_item",
        subject_id=str(item_id),
        data={"project_id": str(project_id), "item_code": line["item_code"]},
    )
    return _view(_row(db, item_id))


def change(
    db: Session,
    actor: Principal,
    item_id: uuid.UUID,
    *,
    quantity: Decimal | None = None,
    needed_on_site: dt.date | None = None,
    lead_time_days: int | None = None,
    note: str | None = None,
    department_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Change what the plan says. Only the five things a person decides."""
    row = _mine(db, actor, item_id)
    changes: dict[str, Any] = {}
    if quantity is not None:
        if quantity <= 0:
            raise Conflict("a planned quantity is more than zero")
        changes["quantity"] = quantity
    if needed_on_site is not None:
        changes["needed_on_site"] = needed_on_site
    if lead_time_days is not None:
        if lead_time_days < 0:
            raise Conflict("a lead time is a number of days, not a negative one")
        changes["lead_time_days"] = lead_time_days
        # A person has overridden it, whoever gave it before.
        changes["lead_time_source"] = "entered"
    if note is not None:
        changes["note"] = note.strip() or None
    if department_id is not None:
        _check_department(db, uuid.UUID(str(row.project_id)), department_id)
        changes["department_id"] = department_id
    if not changes:
        raise Conflict("nothing was changed")

    sets = ", ".join(f"{name} = :{name}" for name in changes)
    db.execute(
        text(
            f"UPDATE procurement_plan_items SET {sets}, updated_by = :by,"  # noqa: S608
            " updated_at = now() WHERE id = :i"
        ),
        {**changes, "by": actor.user_id, "i": item_id},
    )
    record(
        db,
        org_id=actor.org_id,
        action="planner.item_changed",
        actor_user_id=actor.user_id,
        subject_type="plan_item",
        subject_id=str(item_id),
        data={"changed": sorted(changes)},
    )
    return _view(_row(db, item_id))


def from_boq(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID,
    *,
    start_date: dt.date | None = None,
    months: int | None = None,
) -> dict[str, int]:
    """A first plan from the project's approved items: each is needed when its kind usually
    is in a project of this length, and takes its usual time to arrive. What is already on
    the plan is left as it is; every date is a person's to correct."""
    project = require_visible(db, actor, project_id)
    start, length = start_date or project.start_date, months or project.duration_months
    if start is None or length is None:
        raise Conflict("give the project's start date and its length in months first")
    lines = ports.project_lines(db, actor, project_id)
    if lines is None:
        raise Conflict("this company does not have Material Master, so there are no items to plan")
    have = {
        str(r)
        for r in db.scalars(
            text("SELECT project_line_id FROM procurement_plan_items WHERE project_id = :p"),
            {"p": project_id},
        )
    }
    added = 0
    for line in lines:
        quantity = Decimal(line["approved_qty"] or 0)
        if str(line["id"]) in have or quantity <= 0:
            continue
        about = phasing.guess(line["description"], service=False)
        add(
            db,
            actor,
            project_id=project_id,
            project_line_id=uuid.UUID(str(line["id"])),
            quantity=quantity,
            needed_on_site=phasing.needed_by(about.starts, start, length),
            lead_time_days=about.lead_days,
        )
        added += 1
    return {"added": added, "kept": len(have), "without_quantity": len(lines) - added - len(have)}


def everywhere(db: Session, actor: Principal) -> dict[str, Any]:
    """Every live project's plan in one list: each material once, with the projects that
    still have to buy it, the most urgent first."""
    by_item: dict[str, dict[str, Any]] = {}
    totals: list[dict[str, Any]] = []
    for project in projects(db, actor, status="active"):
        one = plan(db, actor, project.id)
        totals.append({**one["project"], "counts": one["counts"]})
        for row in one["items"]:
            if row["status"] == "requisition_raised":
                continue
            entry = by_item.setdefault(
                row["item_id"],
                {
                    **{k: row[k] for k in ("item_id", "item_code", "description", "uom")},
                    "quantity": Decimal(0),
                    "release_rfq_by": row["release_rfq_by"],
                    "status": row["status"],
                    "delay_days": 0,
                    "projects": [],
                },
            )
            entry["quantity"] += Decimal(row["quantity"])
            entry["delay_days"] = max(entry["delay_days"], row["delay_days"])
            if row["release_rfq_by"] < entry["release_rfq_by"]:
                entry |= {"release_rfq_by": row["release_rfq_by"], "status": row["status"]}
            entry["projects"].append(
                {
                    "project_id": row["project_id"],
                    "code": project.code,
                    "quantity": row["quantity"],
                    "needed_on_site": row["needed_on_site"],
                }
            )
    items = sorted(by_item.values(), key=lambda e: (e["release_rfq_by"], e["item_code"]))
    return {
        "projects": totals,
        "items": [{**e, "quantity": str(e["quantity"])} for e in items],
        "not_available": absences("central_consolidation"),
    }


def set_dates(
    db: Session, actor: Principal, project_id: uuid.UUID, rows: list[dict[str, Any]]
) -> int:
    """Take the dates of a frozen schedule. A material on the plan keeps its quantity and
    gets the new dates; one that is not on it yet is added. A material the project's Master
    does not have is passed over. Returns how many rows now carry the schedule's dates."""
    lines = {line["item_code"]: line for line in ports.project_lines(db, actor, project_id) or []}
    have = {
        str(r.project_line_id): r
        for r in db.execute(
            text(
                "SELECT id, project_line_id, needed_on_site, lead_time_days"
                " FROM procurement_plan_items WHERE project_id = :p"
            ),
            {"p": project_id},
        )
    }
    told = 0
    for row in rows:
        line = lines.get(row["item_code"])
        if line is None:
            continue
        told += 1
        dates = {k: row[k] for k in ("needed_on_site", "lead_time_days")}
        old = have.get(str(line["id"]))
        if old is None:
            add(
                db,
                actor,
                project_id=project_id,
                project_line_id=uuid.UUID(str(line["id"])),
                quantity=row["quantity"],
                **dates,
            )
        elif dates != {k: getattr(old, k) for k in dates}:
            change(db, actor, old.id, **dates)
    return told


def remove(db: Session, actor: Principal, item_id: uuid.UUID) -> None:
    """Take a material off the plan. The nudges already sent go with it: they were about
    a row that no longer exists, and a log of them without it would read as an open job."""
    row = _mine(db, actor, item_id)
    db.execute(text("DELETE FROM procurement_plan_items WHERE id = :i"), {"i": item_id})
    record(
        db,
        org_id=actor.org_id,
        action="planner.item_removed",
        actor_user_id=actor.user_id,
        subject_type="plan_item",
        subject_id=str(item_id),
        data={"project_id": str(row.project_id), "item_code": row.item_code},
    )


# -- telling engineering ---------------------------------------------------------------------


def _message(row: Any, release_by: dt.date, today: dt.date) -> str:
    late = (today - release_by).days
    when = (
        f"The RFQ should have gone out {late} day{'' if late == 1 else 's'} ago"
        if late > 0
        else f"Release the RFQ by {release_by.strftime('%d %b %Y')}"
    )
    return (
        f"Time to procure {row.description} ({row.quantity.normalize():,f} {row.uom}). {when};"
        f" lead time {row.lead_time_days} days, needed on site by"
        f" {row.needed_on_site.strftime('%d %b %Y')}. Please raise a requisition."
    )


def nudge(db: Session, actor: Principal, item_id: uuid.UUID) -> dict[str, Any]:
    """Tell the project's team that this material is due to be procured.

    The message is read off the row's own dates, so it is `deterministic` and says so.
    Nothing here decides *whether* a row deserves a nudge beyond its date having come:
    that is what the screen's own list of overdue rows is for.
    """
    row = _mine(db, actor, item_id)
    project_id = uuid.UUID(str(row.project_id))
    rule = release_rule(db, actor.org_id)
    today = dt.date.today()
    release_by, _ = _release_by(row.needed_on_site, row.lead_time_days, rule.buffer_days)
    message = _message(row, release_by, today)

    recipients = members(db, project_id)
    if not recipients:
        raise Conflict(
            "nobody is on this project's team, so there is no one to tell; add the"
            " engineers to the project first"
        )
    notify_many(
        db,
        org_id=actor.org_id,
        recipient_user_ids=recipients,
        source_module=MODULE,
        event_type="planner.due_to_procure",
        title=f"Time to procure {row.item_code}",
        body=message,
        kind="action",
        subject_type="plan_item",
        subject_id=str(item_id),
    )
    _keep_nudge(db, actor, item_id, message, len(recipients))
    record(
        db,
        org_id=actor.org_id,
        action="planner.nudge_sent",
        actor_user_id=actor.user_id,
        subject_type="plan_item",
        subject_id=str(item_id),
        data={"recipients": len(recipients)},
    )
    return {
        "plan_item_id": str(item_id),
        "message": message,
        "method": METHOD,
        "recipients": len(recipients),
    }


def _keep_nudge(
    db: Session, actor: Principal, item_id: uuid.UUID, message: str, recipients: int
) -> None:
    db.execute(
        text(
            "INSERT INTO procurement_plan_nudges (id, org_id, plan_item_id, message,"
            " recipients, sent_by) VALUES (:id, :org, :item, :msg, :n, :by)"
        ),
        {
            "id": uuid.uuid4(),
            "org": actor.org_id,
            "item": item_id,
            "msg": message,
            "n": recipients,
            "by": actor.user_id,
        },
    )


def nudge_due(db: Session, actor: Principal, project_id: uuid.UUID) -> dict[str, Any]:
    """Tell the team of everything that is overdue or due soon, has no requisition and was
    not told about yet: one notification for all of it, and a line each in the log."""
    due = [
        i
        for i in plan(db, actor, project_id)["items"]
        if i["status"] in ("overdue", "due_soon") and i["last_nudge"] is None
    ]
    recipients = members(db, project_id)
    if not recipients:
        raise Conflict(
            "nobody is on this project's team, so there is no one to tell; add the"
            " engineers to the project first"
        )
    if not due:
        return {"items": 0, "recipients": 0}
    today = dt.date.today()
    for item in due:
        row = _row(db, uuid.UUID(item["id"]))
        message = _message(row, dt.date.fromisoformat(item["release_rfq_by"]), today)
        _keep_nudge(db, actor, row.id, message, len(recipients))
    named = ", ".join(i["description"] for i in due[:5])
    more = f" and {len(due) - 5} more" if len(due) > 5 else ""
    notify_many(
        db,
        org_id=actor.org_id,
        recipient_user_ids=recipients,
        source_module=MODULE,
        event_type="planner.due_to_procure",
        title=f"Time to procure {len(due)} {'item' if len(due) == 1 else 'items'}",
        body=f"Please raise requisitions for {named}{more}.",
        kind="action",
        subject_type="project",
        subject_id=str(project_id),
    )
    record(
        db,
        org_id=actor.org_id,
        action="planner.nudge_sent",
        actor_user_id=actor.user_id,
        subject_type="project",
        subject_id=str(project_id),
        data={"items": len(due), "recipients": len(recipients)},
    )
    return {"items": len(due), "recipients": len(recipients)}


def log(db: Session, actor: Principal, project_id: uuid.UUID) -> list[dict[str, Any]]:
    """The Notification log tab: every nudge sent on this project, newest first."""
    require_visible(db, actor, project_id)
    rows = db.execute(
        text(
            "SELECT n.id, n.plan_item_id, i.item_code, i.description, n.message,"
            " n.recipients, n.sent_by, n.sent_at FROM procurement_plan_nudges n"
            " JOIN procurement_plan_items i ON i.id = n.plan_item_id"
            " WHERE i.project_id = :p ORDER BY n.sent_at DESC"
        ),
        {"p": project_id},
    ).all()
    return [
        {
            "id": str(r.id),
            "plan_item_id": str(r.plan_item_id),
            "item_code": r.item_code,
            "description": r.description,
            "message": r.message,
            "method": METHOD,
            "recipients": r.recipients,
            "sent_by": str(r.sent_by),
            "sent_at": r.sent_at.isoformat(),
        }
        for r in rows
    ]
