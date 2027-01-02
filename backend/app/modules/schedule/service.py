"""A project's schedule: drafted from its BOQ, changed by people, frozen, then measured."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.principal import Principal
from app.core.sheets import write_workbook
from app.modules.costing.public import boq_for
from app.modules.schedule import engine, ports, reading
from app.modules.schedule.engine import Activity, Line, Plan
from app.platform.audit.public import record
from app.platform.documents.public import InvalidDocument, soft_delete, store
from app.platform.projects.public import ProjectInfo, require_visible

MODULE = "schedule"
CAPABILITY = "schedule.planning"
PURPOSE = "schedule_document"
MAX_ACTIVITIES = 300
_ACTIVITY = (
    "id, stage, name, start_day, days, follows, lag_days, lines, gangs, percent, started_on,"
    " milestone, base_start, base_days"
)
_DOCUMENT = (
    "id, project_id, document_id, filename, kind, revision, read_note, limits, months, added_by,"
    " added_at"
)


def _audit(db: Session, actor: Principal, action: str, project_id: uuid.UUID, **data: Any) -> None:
    record(
        db,
        org_id=actor.org_id,
        action=f"{MODULE}.{action}",
        actor_user_id=actor.user_id,
        subject_type="project",
        subject_id=str(project_id),
        data=data,
    )


# -- reading what is kept ---------------------------------------------------------------------


def _lines(
    db: Session, actor: Principal, project_id: uuid.UUID
) -> tuple[list[Line], dict[str, str], int | None, bool]:
    """The project's lines, the item code of each need, the BOQ's months, and whether they
    come from a BOQ."""
    boq = boq_for(db, actor, project_id)
    if boq is not None:
        return engine.from_boq(boq), dict(boq["codes"]), boq["months"], True
    items = ports.items(db, actor, project_id)
    return engine.from_items(items), {i["code"]: i["code"] for i in items}, None, False


def _head(db: Session, project_id: uuid.UUID, *, lock: bool = False) -> Any:
    return db.execute(
        text(
            "SELECT start_date, months, baseline_at FROM schedules WHERE project_id = :p"  # noqa: S608 - fixed words
            + (" FOR UPDATE" if lock else "")
        ),
        {"p": project_id},
    ).one_or_none()


def _activities(db: Session, project_id: uuid.UUID) -> list[Activity]:
    rows = db.execute(
        text(
            f"SELECT {_ACTIVITY} FROM schedule_activities"  # noqa: S608 - fixed columns
            " WHERE project_id = :p ORDER BY position, id"
        ),
        {"p": project_id},
    )
    return [
        Activity(
            id=str(r.id),
            stage=r.stage,
            name=r.name,
            start=r.start_day,
            days=r.days,
            follows=str(r.follows) if r.follows else None,
            lag=r.lag_days,
            lines=list(r.lines),
            gangs=r.gangs,
            percent=r.percent,
            started_on=r.started_on,
            milestone=r.milestone,
            base_start=r.base_start,
            base_days=r.base_days,
        )
        for r in rows
    ]


def _params(a: Activity) -> dict[str, Any]:
    return {
        "id": uuid.UUID(a.id),
        "stage": a.stage,
        "name": a.name,
        "start": a.start,
        "days": a.days,
        "follows": uuid.UUID(a.follows) if a.follows else None,
        "lag": a.lag,
        "lines": json.dumps(a.lines),
        "gangs": a.gangs,
        "pct": a.percent,
        "on": a.started_on,
        "mile": a.milestone,
        "bs": a.base_start,
        "bd": a.base_days,
    }


def _add(
    db: Session, actor: Principal, project_id: uuid.UUID, rows: list[Activity], first: int
) -> None:
    # A row can follow one that comes later in the list, so links go in once all exist.
    db.execute(
        text(
            "INSERT INTO schedule_activities (id, org_id, project_id, position, stage, name,"
            " start_day, days, lag_days, lines, gangs, percent, started_on, milestone,"
            " base_start, base_days) VALUES (:id, :o, :p, :at, :stage, :name, :start, :days,"
            " :lag, CAST(:lines AS jsonb), :gangs, :pct, :on, :mile, :bs, :bd)"
        ),
        [
            {**_params(a), "o": actor.org_id, "p": project_id, "at": first + i}
            for i, a in enumerate(rows)
        ],
    )
    _store(db, rows)


def _store(db: Session, rows: list[Activity]) -> None:
    if rows:
        db.execute(
            text(
                "UPDATE schedule_activities SET name = :name, start_day = :start, days = :days,"
                " follows = :follows, lag_days = :lag, gangs = :gangs, percent = :pct,"
                " started_on = :on, base_start = :bs, base_days = :bd WHERE id = :id"
            ),
            [_params(a) for a in rows],
        )
        # The schedule is as new as its newest change.
        db.execute(
            text(
                "UPDATE schedules s SET updated_at = now() FROM schedule_activities a"
                " WHERE a.id = :i AND s.project_id = a.project_id"
            ),
            {"i": uuid.UUID(rows[0].id)},
        )


def _opened(
    db: Session, actor: Principal, project_id: uuid.UUID
) -> tuple[ProjectInfo, Any, list[Activity]]:
    """A schedule about to change, held so that two people do not overwrite each other."""
    project = require_visible(db, actor, project_id)
    head = _head(db, project_id, lock=True)
    if head is None:
        raise Conflict("draft the schedule first")
    return project, head, _activities(db, project_id)


# -- the screen -------------------------------------------------------------------------------


def _document_view(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "document_id": str(row.document_id),
        "filename": row.filename,
        "kind": row.kind,
        "revision": row.revision,
        "read_note": row.read_note,
        "limits": row.limits,
        "months": row.months,
        "added_by": str(row.added_by),
        "added_at": row.added_at.isoformat(),
    }


def documents(db: Session, project_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            f"SELECT {_DOCUMENT} FROM schedule_documents"  # noqa: S608 - fixed columns
            " WHERE project_id = :p ORDER BY added_at DESC, id"
        ),
        {"p": project_id},
    )
    return [_document_view(r) for r in rows]


def view(
    db: Session, actor: Principal, project_id: uuid.UUID, *, as_of: dt.date | None = None
) -> dict[str, Any]:
    project = require_visible(db, actor, project_id)
    lines, _codes, months, from_boq = _lines(db, actor, project_id)
    head = _head(db, project_id)
    kept = documents(db, project_id)
    about = {"id": str(project_id), "code": project.code, "name": project.name}
    if head is None:
        start = project.start_date or dt.date.today()
        return {
            "project": about,
            "drafted": False,
            "from_boq": from_boq,
            "lines": len(lines),
            "start_date": start.isoformat(),
            "months": months or project.duration_months or 12,
            "documents": kept,
        }
    activities = _activities(db, project_id)
    left_out = engine.place(lines, activities)
    plan = Plan(head.start_date, head.months, activities, lines)
    today = dt.date.today()
    at = plan.day(as_of or today)
    limits = [x for d in kept for x in d["limits"] if x["added"]]
    drawing = any(d["kind"] == "drawing" for d in kept)
    return {
        "project": about,
        "drafted": True,
        "from_boq": from_boq,
        "lines": len(lines),
        "start_date": head.start_date.isoformat(),
        "months": head.months,
        "contract_finish": plan.date(plan.whole).isoformat(),
        "finish": plan.date(plan.finish).isoformat(),
        "days_over": plan.finish - plan.whole,
        "baseline_at": head.baseline_at.isoformat() if head.baseline_at else None,
        "as_of": (as_of or today).isoformat(),
        "documents": kept,
        "advice": engine.advice(plan, limits, len(left_out), drawing),
        "calendar": [m.label for m in plan.calendar],
        "activities": [
            {
                "id": a.id,
                "name": a.name,
                "stage": a.stage,
                "milestone": a.milestone,
                "follows": a.follows,
                "may_follow": [
                    b.id
                    for b in activities
                    if b.id != a.id and not engine.follows_itself(activities, a.id, b.id)
                ],
                "start": plan.date(a.start).isoformat(),
                "days": a.days,
                "finish": plan.date(a.end).isoformat(),
                "lines": len(plan.lines_of(a)),
                "value_paise": plan.value(a),
                "percent": a.percent,
                "started_on": a.started_on.isoformat() if a.started_on else None,
                **plan.windows(a),
                **plan.people[a.id],
                **plan.progress(a, at),
            }
            for a in activities
        ],
        "progress": plan.overall(at),
        "materials": [
            {
                "description": m["description"],
                "unit": m["unit"],
                "consumable": m["consumable"],
                "total": str(m["total"]),
                "lead_days": m["lead_days"],
                "order_by": plan.date(m["order_day"]).isoformat(),
                "by_month": [round(v, 1) for v in m["months"]],
            }
            for m in plan.materials()
        ],
        "work": plan.work(),
        "value_by_month": plan.value_by_month(),
        "manpower": plan.manpower(),
        "orders": [
            {**{k: v for k, v in o.items() if k != "issue_day"}, "issue_by": _iso(plan, o)}
            for o in plan.orders()
        ],
    }


def _iso(plan: Plan, order: dict[str, Any]) -> str:
    return plan.date(order["issue_day"]).isoformat()


# -- changing it ------------------------------------------------------------------------------


def draft(
    db: Session, actor: Principal, project_id: uuid.UUID, *, start_date: dt.date, months: int
) -> dict[str, Any]:
    """A first schedule, or a fresh one in place of the last. Its documents stay."""
    require_visible(db, actor, project_id)
    lines, *_ = _lines(db, actor, project_id)
    if not lines:
        raise Conflict(
            "this project has no BOQ and no approved items yet, so there is nothing to schedule"
        )
    db.execute(
        text(
            "INSERT INTO schedules (project_id, org_id, start_date, months, drafted_by)"
            " VALUES (:p, :o, :s, :m, :u) ON CONFLICT (project_id) DO UPDATE SET"
            " start_date = excluded.start_date, months = excluded.months, baseline_at = NULL,"
            " drafted_by = excluded.drafted_by, drafted_at = now(), updated_at = now()"
        ),
        {"p": project_id, "o": actor.org_id, "s": start_date, "m": months, "u": actor.user_id},
    )
    db.execute(text("DELETE FROM schedule_activities WHERE project_id = :p"), {"p": project_id})
    made = engine.draft(lines, months, uuid.uuid4)
    _add(db, actor, project_id, made, 1)
    for row in documents(db, project_id):  # their milestones went with the old activities
        if any(x["added"] for x in row["limits"]):
            limits = [{**x, "added": False} for x in row["limits"]]
            _set_document(db, row["id"], limits=limits)
    _audit(db, actor, "drafted", project_id, activities=len(made), months=months)
    return view(db, actor, project_id)


def set_time(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID,
    *,
    start_date: dt.date | None,
    months: int | None,
) -> dict[str, Any]:
    _project, head, activities = _opened(db, actor, project_id)
    if months is not None and months != head.months:
        engine.rescale(activities, head.months, months)
        _store(db, activities)
    db.execute(
        text(
            "UPDATE schedules SET start_date = :s, months = :m, updated_at = now()"
            " WHERE project_id = :p"
        ),
        {"s": start_date or head.start_date, "m": months or head.months, "p": project_id},
    )
    _audit(db, actor, "time_changed", project_id, start_date=str(start_date or ""), months=months)
    return view(db, actor, project_id)


def add_activity(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID,
    *,
    name: str,
    start: dt.date,
    days: int,
) -> dict[str, Any]:
    _project, head, activities = _opened(db, actor, project_id)
    if len(activities) >= MAX_ACTIVITIES:
        raise Conflict(f"at most {MAX_ACTIVITIES} activities in one schedule")
    day = (start - head.start_date).days
    if day < 0:
        raise Conflict("an activity cannot start before the project does")
    made = Activity(
        id=str(uuid.uuid4()),
        stage="other",
        name=name.strip(),
        start=day,
        days=days,
        gangs=1,
    )
    _add(db, actor, project_id, [made], _next(db, project_id))
    _audit(db, actor, "activity_added", project_id, name=made.name)
    return view(db, actor, project_id)


def _next(db: Session, project_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            text(
                "SELECT coalesce(max(position), 0) + 1 FROM schedule_activities"
                " WHERE project_id = :p"
            ),
            {"p": project_id},
        )
        or 1
    )


def _one(activities: list[Activity], activity_id: uuid.UUID) -> Activity:
    found = next((a for a in activities if a.id == str(activity_id)), None)
    if found is None:
        raise NotAvailable()
    return found


def change_activity(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID,
    activity_id: uuid.UUID,
    changes: dict[str, Any],
) -> dict[str, Any]:
    """Change one activity; everything that follows it moves with it."""
    _project, head, activities = _opened(db, actor, project_id)
    one = _one(activities, activity_id)
    by = {a.id: a for a in activities}
    if changes.get("name"):
        one.name = changes["name"].strip()
    if changes.get("days"):
        one.days = changes["days"]
    if changes.get("start"):
        one.start = (changes["start"] - head.start_date).days
        if one.start < 0:
            raise Conflict("an activity cannot start before the project does")
    if "follows" in changes:
        before = str(changes["follows"]) if changes["follows"] else None
        if before is not None:
            if before not in by:
                raise Conflict("that activity is not on this schedule")
            if engine.follows_itself(activities, one.id, before):
                raise Conflict("an activity cannot follow one that waits for it")
        one.follows = before
    if {"start", "follows"} & changes.keys():
        # Where it now stands against the one before it, kept when that one moves.
        one.lag = one.start - by[one.follows].end if one.follows else 0
    if "gangs" in changes:
        one.gangs = changes["gangs"]
    if "started_on" in changes:
        one.started_on = changes["started_on"]
    if changes.get("percent") is not None:
        one.percent = changes["percent"]
        if one.percent and one.started_on is None:
            planned = head.start_date + dt.timedelta(days=one.start)
            one.started_on = min(planned, dt.date.today())
    engine.flow(activities)
    _store(db, activities)
    told = {k: str(v) for k, v in changes.items()}
    _audit(db, actor, "activity_changed", project_id, activity=one.name, changed=told)
    return view(db, actor, project_id)


def remove_activity(
    db: Session, actor: Principal, project_id: uuid.UUID, activity_id: uuid.UUID
) -> dict[str, Any]:
    _project, _head_row, activities = _opened(db, actor, project_id)
    one = _one(activities, activity_id)
    lines, *_ = _lines(db, actor, project_id)
    if {line.id for line in lines} & set(one.lines):
        raise Conflict("this activity has BOQ lines, so it stays on the schedule")
    for a in activities:
        if a.follows == one.id:
            a.follows, a.lag = None, 0
    _store(db, [a for a in activities if a.id != one.id])
    db.execute(
        text("DELETE FROM schedule_activities WHERE id = :i AND project_id = :p"),
        {"i": activity_id, "p": project_id},
    )
    _audit(db, actor, "activity_removed", project_id, activity=one.name)
    return view(db, actor, project_id)


def freeze(db: Session, actor: Principal, project_id: uuid.UUID) -> dict[str, Any]:
    """Keep today's dates as the plan that progress is measured against, and give the same
    dates to the buying plan so that its reminders follow the schedule."""
    _project, head, activities = _opened(db, actor, project_id)
    for a in activities:
        a.base_start, a.base_days = a.start, a.days
    _store(db, activities)
    db.execute(
        text("UPDATE schedules SET baseline_at = now() WHERE project_id = :p"), {"p": project_id}
    )
    lines, codes, *_ = _lines(db, actor, project_id)
    engine.place(lines, activities)
    plan = Plan(head.start_date, head.months, activities, lines)
    rows = [
        {
            "item_code": codes[m["key"]],
            "quantity": m["total"].quantize(Decimal("0.001")),
            "needed_on_site": plan.date(m["first"]),
            "lead_time_days": m["lead_days"],
        }
        for m in plan.materials()
        if m["key"] in codes and m["total"] > 0
    ]
    told = ports.set_buying_dates(db, actor, project_id, rows)
    _audit(db, actor, "baseline_frozen", project_id, activities=len(activities), dates=told)
    return {
        "schedule": view(db, actor, project_id),
        "buying_dates": told,
        "items": len(rows),
    }


# -- documents --------------------------------------------------------------------------------


def _set_document(db: Session, document_id: str, **changes: Any) -> None:
    for name, value in changes.items():
        if name == "limits":
            db.execute(
                text("UPDATE schedule_documents SET limits = CAST(:v AS jsonb) WHERE id = :i"),
                {"v": json.dumps(value), "i": uuid.UUID(document_id)},
            )
        elif name == "kind":
            db.execute(
                text("UPDATE schedule_documents SET kind = :v WHERE id = :i"),
                {"v": value, "i": uuid.UUID(document_id)},
            )


def _document(db: Session, actor: Principal, document_id: uuid.UUID) -> Any:
    row = db.execute(
        text(
            f"SELECT {_DOCUMENT} FROM schedule_documents"  # noqa: S608 - fixed columns
            " WHERE id = :i FOR UPDATE"
        ),
        {"i": document_id},
    ).one_or_none()
    if row is None:
        raise NotAvailable()
    require_visible(db, actor, row.project_id)
    return row


def add_document(
    db: Session, actor: Principal, project_id: uuid.UUID, *, filename: str, data: bytes
) -> dict[str, Any]:
    require_visible(db, actor, project_id)
    row_id = uuid.uuid4()
    try:
        document = store(
            db,
            org_id=actor.org_id,
            owner_module=MODULE,
            purpose=PURPOSE,
            filename=filename,
            data=data,
            subject=("schedule_document", str(row_id)),
            uploaded_by=actor.user_id,
        ).id
    except InvalidDocument as exc:
        raise Conflict(f"{filename}: {exc}") from exc
    found = reading.read(data, filename)
    base = reading.base_name(filename)[:255]
    revision = db.scalar(
        text("SELECT count(*) FROM schedule_documents WHERE project_id = :p AND base_name = :b"),
        {"p": project_id, "b": base},
    )
    row = db.execute(
        text(
            "INSERT INTO schedule_documents (id, org_id, project_id, document_id, filename,"  # noqa: S608
            " base_name, kind, revision, read_note, limits, months, added_by) VALUES (:id, :o,"
            " :p, :d, :f, :b, :k, :rev, :note, CAST(:lim AS jsonb), :m, :u)"
            f" RETURNING {_DOCUMENT}"
        ),
        {
            "id": row_id,
            "o": actor.org_id,
            "p": project_id,
            "d": document,
            "f": filename[:255],
            "b": base,
            "rev": int(revision or 0),
            "k": reading.kind_of(filename),
            "note": found["note"],
            "lim": json.dumps(found["limits"]),
            "m": found["months"],
            "u": actor.user_id,
        },
    ).one()
    _audit(db, actor, "document_added", project_id, filename=filename[:255])
    return _document_view(row)


def set_document_kind(
    db: Session, actor: Principal, document_id: uuid.UUID, kind: str
) -> dict[str, Any]:
    _document(db, actor, document_id)
    _set_document(db, str(document_id), kind=kind)
    return _document_view(_document(db, actor, document_id))


def remove_document(db: Session, actor: Principal, document_id: uuid.UUID) -> None:
    row = _document(db, actor, document_id)
    db.execute(text("DELETE FROM schedule_documents WHERE id = :i"), {"i": document_id})
    soft_delete(db, row.document_id, owner_module=MODULE, actor=actor.user_id)
    _audit(db, actor, "document_removed", row.project_id, filename=row.filename)


def add_milestone(db: Session, actor: Principal, document_id: uuid.UUID, at: int) -> dict[str, Any]:
    """Put a time limit a document states on the schedule."""
    row = _document(db, actor, document_id)
    limits = list(row.limits)
    if not 0 <= at < len(limits):
        raise NotAvailable()
    if limits[at]["added"]:
        raise Conflict("this limit is on the schedule already")
    _opened(db, actor, row.project_id)
    made = Activity(
        id=str(uuid.uuid4()),
        stage="hand",
        name=f"Milestone: {limits[at]['label']}"[:160],
        start=max(0, limits[at]["days"] - 1),
        days=1,
        gangs=0,
        milestone=True,
    )
    _add(db, actor, row.project_id, [made], _next(db, row.project_id))
    limits[at] = {**limits[at], "added": True}
    _set_document(db, str(document_id), limits=limits)
    _audit(db, actor, "milestone_added", row.project_id, name=made.name)
    return view(db, actor, row.project_id)


def file_of(db: Session, actor: Principal, document_id: uuid.UUID) -> uuid.UUID:
    return uuid.UUID(str(_document(db, actor, document_id).document_id))


# -- Excel ------------------------------------------------------------------------------------


def workbook(db: Session, actor: Principal, project_id: uuid.UUID) -> tuple[str, bytes]:
    s = view(db, actor, project_id)
    if not s["drafted"]:
        raise Conflict("draft the schedule first")
    names = {a["id"]: a["name"] for a in s["activities"]}
    months = s["calendar"]
    schedule: list[list[Any]] = [
        ["Activity", "Follows", "Start", "Days", "Finish", "Planned %", "Actual %"]
    ]
    schedule += [
        [
            a["name"],
            names.get(a["follows"] or ""),
            a["start"],
            a["days"],
            a["finish"],
            a["planned_percent"],
            a["percent"],
        ]
        for a in s["activities"]
    ]
    materials: list[list[Any]] = [["Material", "Unit", "Total", "Order by", *months]]
    materials += [
        [m["description"], m["unit"], Decimal(m["total"]), m["order_by"], *m["by_month"]]
        for m in s["materials"]
    ]
    work: list[list[Any]] = [["Activity", "Unit", "Total", *months]]
    work += [[w["activity"], w["unit"], Decimal(w["total"]), *w["by_month"]] for w in s["work"]]
    people: list[list[Any]] = [["Trade", *months]]
    people += [[p["trade"], *p["by_month"]] for p in s["manpower"]]
    orders: list[list[Any]] = [
        ["Issue by", "Activity", "Kind", "BOQ lines", "Estimated value", "From", "To", "People"]
    ]
    orders += [
        [
            o["issue_by"],
            o["activity"],
            "Subcontract" if o["kind"] == "back_to_back" else "Labour",
            o["lines"],
            Decimal(o["value_paise"]) / 100,
            o["from"],
            o["to"],
            o["people"],
        ]
        for o in s["orders"]
    ]
    return f"Schedule {s['project']['code']}.xlsx", write_workbook(
        [
            ("Schedule", schedule),
            ("Material by month", materials),
            ("Work by month", work),
            ("Manpower", people),
            ("Work orders", orders),
        ]
    )
