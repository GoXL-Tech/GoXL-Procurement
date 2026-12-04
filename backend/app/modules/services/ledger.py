"""How much of a service on a project has been awarded, and how much of that was cancelled.

This is a **read model**: it is filled from what other modules report, never from anything
this module decides. It is append-only and counted once per source event, so a module that
reports the same event twice changes nothing.

**Nothing fills it yet.** The Service Orders module is not built, and this phase invents no
awards. `record_quantity` below is the door that module will use, and it is tested with
made-up event ids so the counting, the idempotency and the company isolation are proven
before the first real event arrives.

What is worked out from the ledger, and what is not:

* `awarded`, `cancelled` - the plain totals of what was reported.
* `net_awarded` = awarded less cancelled. It comes only from the ledger, so it needs no
  agreement about rates or budgets.
* **No balance to award, no approved-scope value and no remaining budget.** Those compare
  the ledger with the approved quantity and the project rates, and which rate applies is
  still open (BRG-M6, BRG-O1), so no such figure is worked out anywhere in this module.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

LEDGER_KINDS = ("awarded", "cancelled")
DEFAULT_PAGE = 50
MAX_PAGE = 200


class InvalidMovement(ValueError):
    """A module reported a quantity that cannot be stored."""


def _positive(qty: str | int | float | Decimal) -> str:
    try:
        amount = Decimal(str(qty))
    except (ArithmeticError, TypeError, ValueError) as exc:
        raise InvalidMovement("qty must be a number") from exc
    if amount <= 0:
        raise InvalidMovement("qty must be above zero")
    if amount.as_tuple().exponent < -4:  # type: ignore[operator]
        raise InvalidMovement("qty allows at most 4 decimal places")
    return str(amount)


def _event(source_module: str, source_event_id: str) -> tuple[str, str]:
    module = source_module.strip()
    event = source_event_id.strip()
    if not module or len(module) > 64:
        raise InvalidMovement("source_module is required")
    if not event or len(event) > 120:
        raise InvalidMovement("source_event_id is required")
    return module, event


def record_quantity(
    db: Session,
    *,
    org_id: uuid.UUID,
    project_line_id: uuid.UUID,
    kind: str,
    qty: str | int | float | Decimal,
    source_module: str,
    source_event_id: str,
) -> bool:
    """Record one movement against a service on a project.

    Returns True when it was stored, and False when that event was already counted. The row
    is written in the caller's own transaction, so the quantity appears only if the award or
    cancellation that caused it was saved too.
    """
    if kind not in LEDGER_KINDS:
        raise InvalidMovement(f"kind must be one of {', '.join(LEDGER_KINDS)}")
    module, event = _event(source_module, source_event_id)
    result = db.execute(
        text(
            "INSERT INTO service_quantity_ledger (id, org_id, project_line_id, kind, qty,"
            " source_module, source_event_id)"
            " VALUES (:id, :o, :line, :kind, CAST(:qty AS numeric), :module, :event)"
            " ON CONFLICT (org_id, source_event_id) DO NOTHING"
        ),
        {
            "id": uuid.uuid4(),
            "o": org_id,
            "line": project_line_id,
            "kind": kind,
            "qty": _positive(qty),
            "module": module,
            "event": event,
        },
    )
    return bool(getattr(result, "rowcount", 0))


def quantities(db: Session, project_line_id: uuid.UUID) -> dict[str, str]:
    """The totals for one service on one project, as text so the decimals are exact."""
    row = db.execute(
        text(
            "SELECT"
            " coalesce(sum(qty) FILTER (WHERE kind = 'awarded'), 0) AS awarded,"
            " coalesce(sum(qty) FILTER (WHERE kind = 'cancelled'), 0) AS cancelled"
            " FROM service_quantity_ledger"
            " WHERE org_id = app_current_org() AND project_line_id = :line"
        ),
        {"line": project_line_id},
    ).one()
    awarded = Decimal(row.awarded)
    cancelled = Decimal(row.cancelled)
    return {
        "awarded": str(awarded),
        "cancelled": str(cancelled),
        "net_awarded": str(awarded - cancelled),
    }


def movements(
    db: Session, project_line_id: uuid.UUID, *, limit: int = DEFAULT_PAGE
) -> list[dict[str, Any]]:
    """The movements behind those totals, newest first."""
    rows = (
        db.execute(
            text(
                "SELECT id, kind, qty, source_module, source_event_id, recorded_at"
                " FROM service_quantity_ledger"
                " WHERE org_id = app_current_org() AND project_line_id = :line"
                " ORDER BY recorded_at DESC, id DESC LIMIT :n"
            ),
            {"line": project_line_id, "n": max(1, min(limit, MAX_PAGE))},
        )
        .mappings()
        .all()
    )
    return [
        {
            "id": str(r["id"]),
            "kind": r["kind"],
            "qty": str(r["qty"]),
            "source_module": r["source_module"],
            "source_event_id": r["source_event_id"],
            "recorded_at": r["recorded_at"],
        }
        for r in rows
    ]
