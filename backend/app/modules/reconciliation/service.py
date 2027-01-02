"""Material reconciliation: what the BOQ work should use, against what was ordered, received
and really used.

The BOQ and the company's norms say what each material needs in all. A person enters how far
the work that uses it has come, and how much was used. The need times the progress is what
should have been used; more than 3% away from it is marked.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.principal import Principal
from app.modules.costing.public import boq_for, with_boq
from app.modules.reconciliation import ports
from app.platform.audit.public import record

MODULE = "reconciliation"
CAPABILITY = "reconciliation.materials"
MATERIAL, CONSUMABLE, FREE_ISSUE = "material", "consumable", "free_issue"
ZERO, HUNDRED = Decimal(0), Decimal(100)
THREE_PLACES = Decimal("0.001")
ALLOWED = Decimal("0.03")  # of what should have been used, either way
ROUNDING = Decimal("1.001")  # an order rounded up to a whole unit's thousandth is not excess
FIELDS = ("done_percent", "used", "received")


def projects(db: Session, actor: Principal) -> list[dict[str, Any]]:
    return with_boq(db, actor)


def _materials(boq: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Each material once, its need added up over the BOQ lines that use it. What was in the
    BOQ and is not any more stays with a need of zero: it may have been ordered."""
    found: dict[str, dict[str, Any]] = {}

    def add(key: str, name: str, unit: str, kind: str, quantity: Decimal) -> None:
        item = found.setdefault(
            key, {"key": key, "name": name, "unit": unit, "kind": kind, "needed": ZERO}
        )
        item["needed"] += quantity

    for line in boq["lines"]:
        for n in line["needs"]:
            kind = CONSUMABLE if n["consumable"] else MATERIAL
            add(n["key"], n["description"], n["unit"], kind, n["quantity"])
        for n in line["client_supplies"]:
            add(n["key"], n["description"], n["unit"], FREE_ISSUE, n["quantity"])
    for key in boq["codes"]:
        kind, _, rest = key.partition("|")
        if kind in (MATERIAL, CONSUMABLE) and key not in found:
            name, _, unit = rest.rpartition("|")
            add(key, name, unit, kind, ZERO)
    return found


def _entered(db: Session, project_id: uuid.UUID) -> dict[str, Any]:
    rows = db.execute(
        text(
            "SELECT item_key, done_percent, used, received FROM material_reconciliation"
            " WHERE project_id = :p"
        ),
        {"p": project_id},
    )
    return {r.item_key: r for r in rows}


def _result(done: Decimal, should: Decimal, used: Decimal) -> str:
    if not done:
        return "no_progress"
    if used - should > should * ALLOWED:
        return "excess"
    if should - used > should * ALLOWED:
        return "under"
    return "matches"


def _plain(value: Decimal | None) -> str | None:
    return None if value is None else f"{value.quantize(THREE_PLACES).normalize():f}"


def _boq(db: Session, actor: Principal, project_id: uuid.UUID) -> dict[str, Any]:
    boq = boq_for(db, actor, project_id)
    if boq is None:
        raise NotAvailable()
    return boq


def _view(
    db: Session, actor: Principal, project_id: uuid.UUID, boq: dict[str, Any]
) -> dict[str, Any]:
    entered, bought = _entered(db, project_id), ports.bought(db, actor, project_id)
    rows = []
    for key, item in _materials(boq).items():
        mine, code = entered.get(key), boq["codes"].get(key)
        free, needed = item["kind"] == FREE_ISSUE, item["needed"].quantize(THREE_PLACES)
        ordered = None if free or bought.ordered is None else bought.ordered.get(code or "", ZERO)
        if free:
            received = mine.received if mine else ZERO
        else:
            received = None if bought.received is None else bought.received.get(code or "", ZERO)
        done, used = (mine.done_percent, mine.used) if mine else (ZERO, ZERO)
        if not needed and not ordered and not used:
            continue
        should = (needed * done / HUNDRED).quantize(THREE_PLACES)
        rows.append(
            {
                "key": key,
                "code": code,
                "name": item["name"],
                "unit": item["unit"],
                "kind": item["kind"],
                "needed": _plain(needed),
                "ordered": _plain(ordered),
                "received": _plain(received),
                "done_percent": _plain(done),
                "should_use": _plain(should),
                "used": _plain(used),
                "difference": _plain(used - should),
                "result": _result(done, should, used),
                "over_ordered": ordered is not None and ordered > needed * ROUNDING,
            }
        )
    order = (MATERIAL, CONSUMABLE, FREE_ISSUE)
    rows.sort(key=lambda r: (order.index(r["kind"]), r["code"] or "", r["name"]))
    project = boq["project"]
    return {
        "project": {"id": str(project_id), "code": project.code, "name": project.name},
        "ordered_known": bought.ordered is not None,
        "received_known": bought.received is not None,
        "counts": {
            "excess": sum(r["result"] == "excess" for r in rows),
            "under": sum(r["result"] == "under" for r in rows),
            "matches": sum(r["result"] == "matches" for r in rows),
            "no_progress": sum(r["result"] == "no_progress" for r in rows),
            "over_ordered": sum(r["over_ordered"] for r in rows),
        },
        "materials": rows,
    }


def overview(db: Session, actor: Principal, project_id: uuid.UUID) -> dict[str, Any]:
    return _view(db, actor, project_id, _boq(db, actor, project_id))


def enter(
    db: Session, actor: Principal, project_id: uuid.UUID, rows: Iterable[dict[str, Any]]
) -> dict[str, Any]:
    """Keep what a person entered. Only the figures sent are changed, so two people filling in
    different columns do not undo each other."""
    boq = _boq(db, actor, project_id)
    known, changes = _materials(boq), []
    for row in rows:
        item = known.get(row["key"])
        if item is None:
            raise Conflict("that material is not in this project's BOQ")
        if "received" in row and item["kind"] != FREE_ISSUE:
            raise Conflict(
                f"{item['name']}: what was received comes from Receive Material, and is entered"
                " here only for what the client supplies"
            )
        given = {f: row[f] for f in FIELDS if f in row}
        if given:
            _keep(db, actor, project_id, row["key"], given)
            changes.append({"material": item["name"], **{f: _plain(v) for f, v in given.items()}})
    if changes:
        record(
            db,
            org_id=actor.org_id,
            action=f"{MODULE}.use_entered",
            actor_user_id=actor.user_id,
            subject_type="project",
            subject_id=str(project_id),
            data={"changes": changes},
        )
    return _view(db, actor, project_id, boq)


def _keep(
    db: Session, actor: Principal, project_id: uuid.UUID, key: str, given: dict[str, Decimal]
) -> None:
    names = ", ".join(given)
    values = ", ".join(f":{f}" for f in given)
    changed = ", ".join(f"{f} = excluded.{f}" for f in given)
    db.execute(
        text(
            f"INSERT INTO material_reconciliation (org_id, project_id, item_key, {names},"  # noqa: S608 - names from FIELDS
            f" updated_by) VALUES (:o, :p, :k, {values}, :u)"
            f" ON CONFLICT (project_id, item_key) DO UPDATE SET {changed},"
            " updated_by = excluded.updated_by, updated_at = now()"
        ),
        {"o": actor.org_id, "p": project_id, "k": key, "u": actor.user_id, **given},
    )
