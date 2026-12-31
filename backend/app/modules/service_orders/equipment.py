"""The equipment on a service order: the cranes, sets and scaffolding a contractor brings, or
the company lends."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.principal import Principal
from app.platform.audit.public import record

_COLUMNS = (
    "id, name, spec, owner, qty, registration, rate_paise, rate_unit, from_date, to_date, added_at"
)
OVER = ("cancelled", "rejected", "closed")


def of_order(db: Session, order_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            f"SELECT {_COLUMNS} FROM service_order_equipment"  # noqa: S608 - fixed columns
            " WHERE order_id = :o ORDER BY added_at, name"
        ),
        {"o": order_id},
    ).mappings()
    return [dict(r) for r in rows]


def counts(db: Session) -> dict[uuid.UUID, int]:
    rows = db.execute(
        text("SELECT order_id, count(*) AS n FROM service_order_equipment GROUP BY order_id")
    )
    return {r.order_id: int(r.n) for r in rows}


def _open_order(db: Session, order_id: uuid.UUID) -> None:
    status = db.scalar(text("SELECT status FROM service_orders WHERE id = :o"), {"o": order_id})
    if status is None:
        raise NotAvailable()
    if status in OVER:
        raise Conflict(f"the order is {status}; its equipment cannot be changed")


def add(
    db: Session, actor: Principal, order_id: uuid.UUID, fields: dict[str, Any]
) -> dict[str, Any]:
    _open_order(db, order_id)
    start, end = fields.get("from_date"), fields.get("to_date")
    if start and end and end < start:
        raise Conflict("the equipment cannot leave before it comes")
    new = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO service_order_equipment (id, org_id, order_id, name, spec, owner, qty,"
            " registration, rate_paise, rate_unit, from_date, to_date, added_by)"
            " VALUES (:id, :org, :o, :name, :spec, :owner, :qty, :registration, :rate_paise,"
            " :rate_unit, :from_date, :to_date, :u)"
        ),
        {**fields, "id": new, "org": actor.org_id, "o": order_id, "u": actor.user_id},
    )
    _audit(db, actor, order_id, "equipment_added", fields["name"])
    return next(e for e in of_order(db, order_id) if e["id"] == new)


def remove(db: Session, actor: Principal, order_id: uuid.UUID, equipment_id: uuid.UUID) -> None:
    _open_order(db, order_id)
    name = db.scalar(
        text("DELETE FROM service_order_equipment WHERE id = :e AND order_id = :o RETURNING name"),
        {"e": equipment_id, "o": order_id},
    )
    if name is None:
        raise NotAvailable()
    _audit(db, actor, order_id, "equipment_removed", name)


def _audit(db: Session, actor: Principal, order_id: uuid.UUID, action: str, name: str) -> None:
    record(
        db,
        org_id=actor.org_id,
        action=f"service_orders.{action}",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="service_order",
        subject_id=str(order_id),
        data={"name": name},
    )
