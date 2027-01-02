"""Work done and client billing.

A site says how much of each BOQ line is done **to date**. A running bill is what is done
and not billed yet, at the BOQ rate. A company that makes its bills elsewhere uploads its
own, and each row is checked against the BOQ and the earlier bills.

Profit on work done is at the **planned** cost of that work. What was really spent is in the
orders and bills, and the orders placed are shown beside it for that reason.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.money import to_paise
from app.core.principal import Principal
from app.core.sheets import Formula, write_workbook
from app.modules.client_billing import ports, reader
from app.modules.costing.public import boq_for
from app.platform.audit.public import record
from app.platform.documents.public import InvalidDocument, soft_delete, store
from app.platform.projects.public import require_visible

MODULE = "client_billing"
CAPABILITY = "client_billing.running_bills"
PURPOSE = "client_bill"
ZERO = Decimal(0)
HUNDRED = Decimal(100)
_BILL = (
    "id, project_id, number, bill_number, bill_date, document_id, filename, value_paise,"
    " retention_percent, to_check, status, certified_paise, raised_by, raised_at"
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


def _boq(db: Session, actor: Principal, project_id: uuid.UUID) -> dict[str, Any]:
    found = boq_for(db, actor, project_id)
    if found is None:
        raise NotAvailable()
    return found


def _turn(db: Session, project_id: uuid.UUID) -> None:
    """One bill at a time on a project, so that no work is billed twice."""
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"client-bill:{project_id}"},
    )


def _done(db: Session, project_id: uuid.UUID) -> dict[str, Decimal]:
    rows = db.execute(
        text("SELECT line_id, done FROM client_bill_work WHERE project_id = :p"), {"p": project_id}
    )
    return {str(r.line_id): r.done for r in rows}


def _billed(db: Session, project_id: uuid.UUID) -> dict[str, Decimal]:
    rows = db.execute(
        text(
            "SELECT l.line_id, sum(l.quantity) AS billed FROM client_bill_lines l"
            " JOIN client_bills b ON b.id = l.bill_id"
            " WHERE b.project_id = :p AND l.line_id IS NOT NULL GROUP BY l.line_id"
        ),
        {"p": project_id},
    )
    return {str(r.line_id): r.billed for r in rows}


def _payable(bill: Any) -> int | None:
    """What the client owes on a bill it has certified, after holding back the retention."""
    if bill.certified_paise is None:
        return None
    kept = to_paise(Decimal(bill.certified_paise) * bill.retention_percent / HUNDRED)
    return int(bill.certified_paise) - kept


def _view(bill: Any) -> dict[str, Any]:
    return {
        "id": str(bill.id),
        "number": bill.number,
        "name": f"RA-{bill.number}",
        "bill_number": bill.bill_number,
        "bill_date": bill.bill_date.isoformat(),
        "document_id": str(bill.document_id) if bill.document_id else None,
        "filename": bill.filename,
        "value_paise": bill.value_paise,
        "retention_percent": str(bill.retention_percent),
        "to_check": bill.to_check,
        "status": bill.status,
        "certified_paise": bill.certified_paise,
        "payable_paise": _payable(bill),
        "raised_by": str(bill.raised_by),
        "raised_at": bill.raised_at.isoformat(),
    }


def _bills(db: Session, project_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            f"SELECT {_BILL} FROM client_bills"  # noqa: S608 - fixed columns
            " WHERE project_id = :p ORDER BY number DESC"
        ),
        {"p": project_id},
    ).all()
    out = [_view(r) for r in rows]
    for i, bill in enumerate(out):
        bill["can_remove"] = i == 0 and bill["status"] == "submitted"
    return out


def overview(db: Session, actor: Principal, project_id: uuid.UUID) -> dict[str, Any]:
    boq = _boq(db, actor, project_id)
    done, billed = _done(db, project_id), _billed(db, project_id)
    lines, value, cost, labour, to_bill = [], ZERO, ZERO, ZERO, 0
    for line in boq["lines"]:
        key = str(line["id"])
        have, before = done.get(key, ZERO), billed.get(key, ZERO)
        value += have * line["rate_paise"]
        cost += have * line["cost_paise"]
        labour += have * line["labour_paise"]
        next_bill = max(ZERO, have - before)
        to_bill += to_paise(next_bill * line["rate_paise"])
        lines.append(
            {
                "id": key,
                "code": line["code"],
                "name": line["name"],
                "section": line["section"],
                "unit": line["unit"],
                "quantity": str(line["quantity"]),
                "billed": str(before),
                "done": str(have),
                "next_bill": str(next_bill),
                "rate_paise": line["rate_paise"],
                "done_paise": to_paise(have * line["rate_paise"]),
                "above_boq": have > line["quantity"],
            }
        )
    share = Decimal(boq["retention_percent"])
    held = to_paise(to_bill * share / HUNDRED)
    bills = _bills(db, project_id)
    whole = boq["value_paise"]
    return {
        "project": {
            "id": str(project_id),
            "code": boq["project"].code,
            "name": boq["project"].name,
        },
        "retention_percent": str(share),
        "contract_paise": whole,
        "done_paise": to_paise(value),
        "done_percent": str(round(value / whole * 100, 1)) if whole else None,
        "planned_cost_paise": to_paise(cost),
        "planned_labour_paise": to_paise(labour),
        "profit_paise": to_paise(value) - to_paise(cost),
        "ordered_paise": ports.ordered(db, actor, project_id),
        "next_bill": {
            "value_paise": to_bill,
            "retention_paise": held,
            "payable_paise": to_bill - held,
        },
        "billed_paise": sum(b["value_paise"] for b in bills),
        "certified_paise": sum(b["certified_paise"] or 0 for b in bills),
        "received_paise": sum(b["payable_paise"] or 0 for b in bills if b["status"] == "paid"),
        "lines": lines,
        "bills": bills,
    }


def measure(
    db: Session, actor: Principal, project_id: uuid.UUID, rows: list[tuple[uuid.UUID, Decimal]]
) -> dict[str, Any]:
    """The total quantity done to date for some lines. Less than what is already billed is
    refused: that work is on a bill the client holds."""
    boq = _boq(db, actor, project_id)
    _turn(db, project_id)
    lines = {str(line["id"]): line for line in boq["lines"]}
    billed = _billed(db, project_id)
    for line_id, quantity in rows:
        line = lines.get(str(line_id))
        if line is None:
            raise Conflict("that line is not in this project's BOQ")
        before = billed.get(str(line_id), ZERO)
        if quantity < before:
            raise Conflict(
                f"{line['code']}: {before.normalize():f} {line['unit']} is already billed, so"
                " the total done cannot be less"
            )
        _set_done(db, actor, project_id, line_id, quantity)
    _audit(db, actor, "work_measured", project_id, lines=len(rows))
    return overview(db, actor, project_id)


def _set_done(
    db: Session, actor: Principal, project_id: uuid.UUID, line_id: uuid.UUID, quantity: Decimal
) -> None:
    db.execute(
        text(
            "INSERT INTO client_bill_work (org_id, project_id, line_id, done, updated_by)"
            " VALUES (:o, :p, :l, :d, :u) ON CONFLICT (project_id, line_id) DO UPDATE"
            " SET done = excluded.done, updated_by = excluded.updated_by, updated_at = now()"
        ),
        {"o": actor.org_id, "p": project_id, "l": line_id, "d": quantity, "u": actor.user_id},
    )


def _insert(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID,
    *,
    bill_id: uuid.UUID,
    value_paise: int,
    retention: Decimal,
    lines: list[dict[str, Any]],
    bill_number: str | None,
    bill_date: dt.date,
    document: tuple[uuid.UUID, str] | None = None,
) -> dict[str, Any]:
    number = int(
        db.scalar(
            text("SELECT coalesce(max(number), 0) + 1 FROM client_bills WHERE project_id = :p"),
            {"p": project_id},
        )
        or 1
    )
    db.execute(
        text(
            "INSERT INTO client_bills (id, org_id, project_id, number, bill_number, bill_date,"
            " document_id, filename, value_paise, retention_percent, to_check, raised_by)"
            " VALUES (:id, :o, :p, :n, :own, :date, :doc, :file, :v, :ret, :chk, :u)"
        ),
        {
            "id": bill_id,
            "o": actor.org_id,
            "p": project_id,
            "n": number,
            "own": bill_number,
            "date": bill_date,
            "doc": document[0] if document else None,
            "file": document[1][:255] if document else None,
            "v": value_paise,
            "ret": retention,
            "chk": sum(1 for line in lines if line["checks"]),
            "u": actor.user_id,
        },
    )
    if lines:
        db.execute(
            text(
                "INSERT INTO client_bill_lines (id, org_id, bill_id, position, line_id, code,"
                " description, unit, quantity, rate_paise, value_paise, checks) VALUES (:id, :o,"
                " :b, :at, :l, :c, :d, :u, :q, :r, :v, CAST(:chk AS jsonb))"
            ),
            [
                {
                    "id": uuid.uuid4(),
                    "o": actor.org_id,
                    "b": bill_id,
                    "at": at,
                    "l": line["line_id"],
                    "c": line["code"],
                    "d": line["description"],
                    "u": line["unit"],
                    "q": line["this_bill"],
                    "r": line["rate_paise"],
                    "v": line["value_paise"],
                    "chk": json.dumps(line["checks"]),
                }
                for at, line in enumerate(lines)
            ],
        )
    _audit(db, actor, "bill_raised", project_id, bill=f"RA-{number}", value_paise=value_paise)
    return one(db, actor, bill_id)


def raise_bill(
    db: Session, actor: Principal, project_id: uuid.UUID, *, bill_date: dt.date
) -> dict[str, Any]:
    """Bill everything that is done and not billed yet."""
    boq = _boq(db, actor, project_id)
    _turn(db, project_id)
    done, billed = _done(db, project_id), _billed(db, project_id)
    lines = []
    for line in boq["lines"]:
        now = done.get(str(line["id"]), ZERO) - billed.get(str(line["id"]), ZERO)
        if now <= 0:
            continue
        lines.append(
            {
                "line_id": str(line["id"]),
                "code": line["code"],
                "description": line["name"],
                "unit": line["unit"],
                "this_bill": now,
                "rate_paise": line["rate_paise"],
                "value_paise": to_paise(now * line["rate_paise"]),
                "checks": ["More than the BOQ"] if done[str(line["id"])] > line["quantity"] else [],
            }
        )
    value = sum(line["value_paise"] for line in lines)
    if value <= 0:
        raise Conflict("there is no work to bill: enter what is done to date first")
    return _insert(
        db,
        actor,
        project_id,
        bill_id=uuid.uuid4(),
        value_paise=value,
        retention=Decimal(boq["retention_percent"]),
        lines=lines,
        bill_number=None,
        bill_date=bill_date,
    )


def _checked(
    db: Session,
    boq: dict[str, Any],
    project_id: uuid.UUID,
    data: bytes,
    filename: str,
    chosen: dict[int, str | None],
) -> list[dict[str, Any]] | None:
    rows = reader.read(data, filename)
    if rows is None:
        return None
    lines = {str(line["id"]): line for line in boq["lines"]}
    reader.match(rows, boq["lines"])
    for row in rows:
        if row["row"] in chosen:
            pick = chosen[row["row"]]
            if pick is not None and pick not in lines:
                raise Conflict("that line is not in this project's BOQ")
            row["line_id"] = pick
    reader.check(rows, lines, _billed(db, project_id))
    return rows


def read_bill(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID,
    *,
    filename: str,
    data: bytes,
    chosen: dict[int, str | None],
) -> dict[str, Any]:
    """What is in a bill the company made itself. Nothing is kept until it is recorded."""
    boq = _boq(db, actor, project_id)
    rows = _checked(db, boq, project_id, data, filename, chosen)
    return {
        "filename": filename,
        "readable": rows is not None,
        "value_paise": None if rows is None else sum(r["value_paise"] for r in rows),
        "to_check": None if rows is None else sum(1 for r in rows if r["checks"]),
        "lines": [
            {
                "row": r["row"],
                "code": r["code"],
                "description": r["description"],
                "unit": r["unit"],
                "quantity": str(r["this_bill"]),
                "rate_paise": r["rate_paise"],
                "value_paise": r["value_paise"],
                "line_id": r["line_id"],
                "checks": r["checks"],
            }
            for r in rows or []
        ],
    }


def record_bill(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID,
    *,
    filename: str,
    data: bytes,
    chosen: dict[int, str | None],
    bill_number: str,
    bill_date: dt.date,
    value_paise: int | None,
) -> dict[str, Any]:
    boq = _boq(db, actor, project_id)
    _turn(db, project_id)
    number = bill_number.strip()
    if db.scalar(
        text("SELECT 1 FROM client_bills WHERE project_id = :p AND lower(bill_number) = lower(:n)"),
        {"p": project_id, "n": number},
    ):
        raise Conflict("a bill with this number is already recorded")
    rows = _checked(db, boq, project_id, data, filename, chosen)
    value = value_paise if rows is None else sum(r["value_paise"] for r in rows)
    if not value or value <= 0:
        raise Conflict("enter the bill's value before GST")
    bill_id = uuid.uuid4()
    try:
        document = store(
            db,
            org_id=actor.org_id,
            owner_module=MODULE,
            purpose=PURPOSE,
            filename=filename,
            data=data,
            subject=("client_bill", str(bill_id)),
            uploaded_by=actor.user_id,
        ).id
    except InvalidDocument as exc:
        raise Conflict(str(exc)) from exc
    bill = _insert(
        db,
        actor,
        project_id,
        bill_id=bill_id,
        value_paise=value,
        retention=Decimal(boq["retention_percent"]),
        lines=rows or [],
        bill_number=number,
        bill_date=bill_date,
        document=(document, filename),
    )
    # Work on a bill is work done, whether or not the site entered it.
    done, billed = _done(db, project_id), _billed(db, project_id)
    for key in {r["line_id"] for r in rows or [] if r["line_id"]}:
        if billed[key] > done.get(key, ZERO):
            _set_done(db, actor, project_id, uuid.UUID(key), billed[key])
    return bill


def _row(db: Session, actor: Principal, bill_id: uuid.UUID, *, lock: bool = False) -> Any:
    row = db.execute(
        text(
            f"SELECT {_BILL} FROM client_bills WHERE id = :i"  # noqa: S608 - fixed columns
            + (" FOR UPDATE" if lock else "")
        ),
        {"i": bill_id},
    ).one_or_none()
    if row is None:
        raise NotAvailable()
    require_visible(db, actor, row.project_id)
    return row


def one(db: Session, actor: Principal, bill_id: uuid.UUID) -> dict[str, Any]:
    bill = _row(db, actor, bill_id)
    lines = db.execute(
        text(
            "SELECT line_id, code, description, unit, quantity, rate_paise, value_paise, checks"
            " FROM client_bill_lines WHERE bill_id = :b ORDER BY position"
        ),
        {"b": bill_id},
    ).mappings()
    return {
        **_view(bill),
        "project_id": str(bill.project_id),
        "lines": [
            {
                **line,
                "line_id": str(line["line_id"]) if line["line_id"] else None,
                "quantity": str(line["quantity"]),
            }
            for line in lines
        ],
    }


def set_status(
    db: Session,
    actor: Principal,
    bill_id: uuid.UUID,
    *,
    status: str,
    certified_paise: int | None,
) -> dict[str, Any]:
    """Where the client has got to with a bill. A certified amount nobody types is the whole
    bill, and a step taken by mistake can be taken back."""
    bill = _row(db, actor, bill_id, lock=True)
    amount: int | None
    if status == "submitted":
        amount = None
    elif certified_paise is not None:
        amount = certified_paise
    else:
        amount = bill.value_paise if bill.certified_paise is None else bill.certified_paise
    db.execute(
        text(
            "UPDATE client_bills SET status = :s, certified_paise = :c, updated_at = now()"
            " WHERE id = :i"
        ),
        {"s": status, "c": amount, "i": bill_id},
    )
    _audit(
        db,
        actor,
        "bill_status",
        bill.project_id,
        bill=f"RA-{bill.number}",
        before=bill.status,
        after=status,
        certified_paise=amount,
    )
    return one(db, actor, bill_id)


def remove(db: Session, actor: Principal, bill_id: uuid.UUID) -> None:
    """Take back the last bill while the client has not acted on it. An earlier one stays,
    because the later ones were worked out from it."""
    bill = _row(db, actor, bill_id)
    _turn(db, bill.project_id)
    bill = _row(db, actor, bill_id, lock=True)
    last = db.scalar(
        text("SELECT max(number) FROM client_bills WHERE project_id = :p"), {"p": bill.project_id}
    )
    if bill.status != "submitted" or bill.number != last:
        raise Conflict("only the last bill can be removed, and only before it is certified")
    db.execute(text("DELETE FROM client_bills WHERE id = :i"), {"i": bill_id})
    if bill.document_id:
        soft_delete(db, bill.document_id, owner_module=MODULE, actor=actor.user_id)
    _audit(db, actor, "bill_removed", bill.project_id, bill=f"RA-{bill.number}")


def sheet(db: Session, actor: Principal, project_id: uuid.UUID) -> tuple[str, bytes]:
    """The Excel format for a bill: the BOQ, what is billed, and an empty column to fill."""
    boq = _boq(db, actor, project_id)
    billed = _billed(db, project_id)
    rows: list[list[Any]] = [
        [
            "Item code",
            "Description",
            "Unit",
            "BOQ quantity",
            "Previously billed",
            "This bill quantity",
            "Rate",
            "This bill amount",
        ]
    ]
    for n, line in enumerate(boq["lines"], start=2):
        rows.append(
            [
                line["code"],
                line["name"],
                line["unit"],
                line["quantity"],
                billed.get(str(line["id"]), ZERO),
                None,
                Decimal(line["rate_paise"]) / HUNDRED,
                Formula(f"F{n}*G{n}"),
            ]
        )
    return f"RA bill {boq['project'].code}.xlsx", write_workbook([("RA bill", rows)])
