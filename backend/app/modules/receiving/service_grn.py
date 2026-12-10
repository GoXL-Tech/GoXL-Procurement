"""Service GRN (prototype "Receive Material", tab "Service GRN").

The work actually executed and accepted at site against a service order the vendor has
acknowledged: per order line the quantity accepted in this entry, never more than what is
left (ordered - accepted in earlier service GRNs), with the measurement / work-done
reference, the work area, the contractor's representative, the measurement sheet or photos
and remarks. Numbered `SGRN-<year>-<0001>`. The engineering in-charge confirms it.

The orders come from Service Orders through a port (`ports.service_orders`); a company
without Service Orders sees this tab as not available.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.events import publish
from app.core.principal import Principal
from app.modules.receiving import ports, routing
from app.modules.receiving.files import attach, attachments
from app.modules.receiving.service import (
    CONFIRM,
    MODULE,
    RECORD,
    VIEW,
    InvalidReceipt,
    _clean,
    _codes,
    _lock,
    _names,
    _qty,
    _require,
    _Scope,
    today,
)
from app.platform.audit.public import record

KIND = "service_grn"


class _Orders:
    """The receivable service orders this person may see."""

    def __init__(self, db: Session, actor: Principal) -> None:
        self.db, self.actor = db, actor
        self.scope = _Scope(db, actor)
        rows = ports.service_orders(db, actor.org_id)
        self.available = rows is not None
        self.rows = [o for o in rows or [] if self.sees(o["project_id"])]

    def sees(self, project_id: uuid.UUID | None) -> bool:
        if project_id is None:
            return not self.scope.limited  # no project: no store to tie it to
        return self.scope.project(project_id)

    def get(self, order_id: uuid.UUID) -> dict[str, Any]:
        order = next((o for o in self.rows if o["id"] == order_id), None)
        if order is None:
            raise NotAvailable()
        return order


def _accepted(db: Session, order_ids: list[uuid.UUID]) -> dict[uuid.UUID, Decimal]:
    rows = db.execute(
        text(
            "SELECT l.order_line_id, sum(l.qty) AS q FROM receiving_service_grn_lines l"
            " JOIN receiving_service_grns g ON g.id = l.grn_id"
            " WHERE g.order_id = ANY (CAST(:ids AS uuid[])) GROUP BY l.order_line_id"
        ),
        {"ids": [str(i) for i in order_ids]},
    ).all()
    return {r.order_line_id: Decimal(r.q) for r in rows}


def _counts(db: Session, order_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    rows = db.execute(
        text(
            "SELECT order_id, count(*) AS n FROM receiving_service_grns"
            " WHERE order_id = ANY (CAST(:ids AS uuid[])) GROUP BY order_id"
        ),
        {"ids": [str(i) for i in order_ids]},
    ).all()
    return {r.order_id: r.n for r in rows}


def orders(db: Session, actor: Principal) -> dict[str, Any]:
    """Service orders awaiting work receipt, each line with ordered, accepted till now and
    balance, and the share of the order's value accepted so far."""
    _require(actor, VIEW, RECORD, CONFIRM)
    seen = _Orders(db, actor)
    ids = [o["id"] for o in seen.rows]
    done = _accepted(db, ids)
    counts = _counts(db, ids)
    vendors = _names(db, actor.org_id, {str(o["vendor_org_id"]) for o in seen.rows})
    codes = _codes(db, {str(o["project_id"]) for o in seen.rows if o["project_id"]})
    out = []
    for o in seen.rows:
        lines, value, got = [], Decimal(0), Decimal(0)
        for line in o["lines"]:
            ordered = Decimal(line["qty"])
            accepted = done.get(line["id"], Decimal(0))
            value += ordered * line["rate_paise"]
            got += min(ordered, accepted) * line["rate_paise"]
            lines.append(
                {
                    "id": str(line["id"]),
                    "line_no": line["line_no"],
                    "service_code": line["service_code"],
                    "title": line["title"],
                    "unit": line["unit"],
                    "ordered": str(ordered),
                    "accepted": str(accepted),
                    "balance": str(max(Decimal(0), ordered - accepted)),
                }
            )
        out.append(
            {
                "order_id": str(o["id"]),
                "order_no": o["order_no"],
                "title": o["title"],
                "status": o["status"],
                "vendor_org_id": str(o["vendor_org_id"]),
                "vendor_name": vendors.get(str(o["vendor_org_id"])),
                "project_id": str(o["project_id"]) if o["project_id"] else None,
                "project_code": codes.get(str(o["project_id"]), "") if o["project_id"] else "",
                "site": o["site"],
                "accepted_pct": round(float(got * 100 / value)) if value else 0,
                "service_grns": counts.get(o["id"], 0),
                "lines": lines,
            }
        )
    return {"available": seen.available, "orders": out}


def _next_number(db: Session, org_id: uuid.UUID, year: int) -> str:
    _lock(db, f"receiving:sgrn-number:{org_id}")
    prefix = f"SGRN-{year}-"
    n = db.scalar(
        text("SELECT count(*) FROM receiving_service_grns WHERE number LIKE :p"),
        {"p": f"{prefix}%"},
    )
    return f"{prefix}{int(n or 0) + 1:04d}"


def record_service_grn(
    db: Session,
    actor: Principal,
    order_id: uuid.UUID,
    *,
    lines: dict[uuid.UUID, Any],
    received_on: Any = None,
    measurement_ref: str | None = None,
    work_area: str | None = None,
    contractor_rep: str | None = None,
    remarks: str | None = None,
    files: list[tuple[str, bytes]] | None = None,
    department_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    _require(actor, RECORD)
    seen = _Orders(db, actor)
    if not seen.available:
        raise NotAvailable()
    order = seen.get(order_id)
    dept = None
    if order["project_id"] is not None:
        try:
            dept = routing.department_for(db, order["project_id"], department_id)
        except routing.InvalidRoute as exc:
            raise InvalidReceipt(str(exc)) from exc
    elif department_id is not None:
        raise InvalidReceipt("an order without a project has no departments")
    on = received_on or today()
    if on > today():
        raise InvalidReceipt("the service GRN date cannot be in the future")
    _lock(db, f"receiving:so:{order_id}")
    done = _accepted(db, [order_id])
    by_id = {line["id"]: line for line in order["lines"]}
    entry: list[tuple[dict[str, Any], Decimal]] = []
    for line_id, raw in lines.items():
        line = by_id.get(line_id)
        if line is None:
            raise InvalidReceipt("a line does not belong to this service order")
        q = _qty(raw, f"the quantity of {line['title']}")
        if q == 0:
            continue
        balance = Decimal(line["qty"]) - done.get(line_id, Decimal(0))
        if q > balance:
            raise InvalidReceipt(
                f"{line['title']}: the quantity exceeds the balance of the order ({balance})"
            )
        entry.append((line, q))
    if not entry:
        raise InvalidReceipt("enter the accepted quantity for at least one service line")
    grn_id = uuid.uuid4()
    number = _next_number(db, actor.org_id, on.year)
    db.execute(
        text(
            "INSERT INTO receiving_service_grns (id, org_id, number, order_id, order_no,"
            " vendor_org_id, project_id, received_on, measurement_ref, work_area,"
            " contractor_rep, remarks, recorded_by, department_id) VALUES (:id, :o, :n, :so,"
            " :sono, :v, :p, :d, :m, :a, :rep, :r, :u, :dep)"
        ),
        {
            "dep": dept,
            "id": grn_id,
            "o": actor.org_id,
            "n": number,
            "so": order_id,
            "sono": order["order_no"],
            "v": order["vendor_org_id"],
            "p": order["project_id"],
            "d": on,
            "m": _clean(measurement_ref, 100),
            "a": _clean(work_area, 200),
            "rep": _clean(contractor_rep, 120),
            "r": _clean(remarks, 1000),
            "u": actor.user_id,
        },
    )
    for line, q in entry:
        db.execute(
            text(
                "INSERT INTO receiving_service_grn_lines (grn_id, org_id, order_line_id,"
                " line_no, service_code, title, unit, qty) VALUES (:g, :o, :l, :no, :c, :t,"
                " :un, :q)"
            ),
            {
                "g": grn_id,
                "o": actor.org_id,
                "l": line["id"],
                "no": line["line_no"],
                "c": line["service_code"],
                "t": line["title"],
                "un": line["unit"],
                "q": q,
            },
        )
    for name, data in files or []:
        attach(db, actor, KIND, grn_id, "measurement", name, data)
    publish(
        db,
        org_id=actor.org_id,
        module=MODULE,
        event_type="receiving.service_grn_recorded",
        version=1,
        payload={
            "service_grn_id": str(grn_id),
            "number": number,
            "order_id": str(order_id),
            "order_no": order["order_no"],
            "vendor_org_id": str(order["vendor_org_id"]),
            "project_id": str(order["project_id"]) if order["project_id"] else None,
            "received_on": on.isoformat(),
            "lines": [{"order_line_id": str(line["id"]), "qty": str(q)} for line, q in entry],
        },
    )
    record(
        db,
        org_id=actor.org_id,
        action="receiving.service_grn_recorded",
        actor_user_id=actor.user_id,
        subject_type="receiving_service_grn",
        subject_id=str(grn_id),
        data={"number": number, "order": order["order_no"], "lines": len(entry)},
    )
    return service_grn(db, actor, grn_id)


_SQL = (
    "SELECT g.*, f.confirmed_by, f.confirmed_at, f.remarks AS confirm_remarks"
    " FROM receiving_service_grns g LEFT JOIN receiving_receipt_confirmations f"
    " ON f.kind = 'service_grn' AND f.subject_id = g.id"
)


def _view(db: Session, row: Any) -> dict[str, Any]:
    lines = db.execute(
        text(
            "SELECT order_line_id, line_no, service_code, title, unit, qty"
            " FROM receiving_service_grn_lines WHERE grn_id = :g ORDER BY line_no"
        ),
        {"g": row.id},
    ).all()
    return {
        "id": str(row.id),
        "number": row.number,
        "order_id": str(row.order_id),
        "order_no": row.order_no,
        "vendor_org_id": str(row.vendor_org_id),
        "project_id": str(row.project_id) if row.project_id else None,
        "received_on": row.received_on,
        "measurement_ref": row.measurement_ref,
        "work_area": row.work_area,
        "contractor_rep": row.contractor_rep,
        "remarks": row.remarks,
        "lines": [
            {
                "order_line_id": str(x.order_line_id),
                "line_no": x.line_no,
                "service_code": x.service_code,
                "title": x.title,
                "unit": x.unit,
                "qty": str(x.qty),
            }
            for x in lines
        ],
        "files": attachments(db, KIND, row.id),
        "recorded_by": str(row.recorded_by),
        "recorded_at": row.recorded_at,
        "confirmed": row.confirmed_at is not None,
        "confirmed_by": str(row.confirmed_by) if row.confirmed_by else None,
        "confirmed_at": row.confirmed_at,
        "confirm_remarks": row.confirm_remarks,
        "department_id": str(row.department_id) if row.department_id else None,
    }


def _mine(db: Session, actor: Principal, row: Any) -> bool:
    """The department head who confirms this receipt (R-1)."""
    return (
        row.project_id is not None
        and routing.confirmer(db, row.project_id, row.department_id) == actor.user_id
    )


def _visible(scope: _Scope, row: Any) -> bool:
    if row.project_id is None:
        return not scope.limited
    return scope.project(row.project_id)


def service_grn(db: Session, actor: Principal, grn_id: uuid.UUID) -> dict[str, Any]:
    row = db.execute(text(_SQL + " WHERE g.id = :g"), {"g": grn_id}).one_or_none()
    if row is not None and _mine(db, actor, row):
        return _view(db, row)
    _require(actor, VIEW, RECORD, CONFIRM)
    if row is None or not _visible(_Scope(db, actor), row):
        raise NotAvailable()
    return _view(db, row)


def service_grns(
    db: Session, actor: Principal, *, awaiting_confirmation: bool = False
) -> list[dict[str, Any]]:
    if awaiting_confirmation:
        if CONFIRM not in actor.permissions and not routing.heads_any(db, actor):
            _require(actor, CONFIRM)
        rows = db.execute(
            text(_SQL + " WHERE f.subject_id IS NULL ORDER BY g.recorded_at DESC, g.id")
        ).all()
        scope = _Scope(db, actor)
        return [
            _view(db, r)
            for r in rows
            if _mine(db, actor, r)
            or (
                _visible(scope, r)
                and (
                    CONFIRM in actor.permissions
                    if r.project_id is None
                    else routing.may_confirm(db, actor, r.project_id, r.department_id)
                )
            )
        ]
    _require(actor, VIEW, RECORD, CONFIRM)
    scope = _Scope(db, actor)
    rows = db.execute(text(_SQL + " ORDER BY g.recorded_at DESC, g.id")).all()
    return [_view(db, r) for r in rows if _visible(scope, r)]


def confirm(
    db: Session, actor: Principal, grn_id: uuid.UUID, *, remarks: str | None = None
) -> dict[str, Any]:
    current = service_grn(db, actor, grn_id)
    if current["project_id"] is None:
        _require(actor, CONFIRM)
    else:
        routing.check_confirm(db, actor, current["project_id"], current["department_id"])
    if current["confirmed"]:
        raise Conflict(f"{current['number']} is already confirmed")
    db.execute(
        text(
            "INSERT INTO receiving_receipt_confirmations (kind, subject_id, org_id,"
            " confirmed_by, remarks) VALUES ('service_grn', :g, :o, :u, :r)"
            " ON CONFLICT DO NOTHING"
        ),
        {"g": grn_id, "o": actor.org_id, "u": actor.user_id, "r": _clean(remarks, 500)},
    )
    record(
        db,
        org_id=actor.org_id,
        action="receiving.service_grn_confirmed",
        actor_user_id=actor.user_id,
        subject_type="receiving_service_grn",
        subject_id=str(grn_id),
        data={"number": current["number"]},
    )
    return service_grn(db, actor, grn_id)
