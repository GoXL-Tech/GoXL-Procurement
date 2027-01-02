"""How much of a material has been ordered and received, and what it has cost.

Both are **read models**: they are filled from what other modules report, never from
anything this module decides. Both are append-only and counted once per source event, so a
module that reports the same event twice changes nothing.

**Who fills them.** Purchase Orders records what it orders (and at what rate) and what it
cancels, and Receive Material records what was accepted, each through the two `record_*`
functions below and in the same transaction as the order or the receipt itself.

**What belongs to one order line** shares the start of its event id: Purchase Orders sends
`po:<id>:<line>:ordered`, `...:price` and `...:cancelled`. Two rules rest on that:

* A cancellation counts only if its order was counted. Orders issued before 30 Dec 2026 were
  never reported; subtracting one now would leave less than nothing ordered, and let the
  project buy more than was approved.
* A cancelled order's price stays stored but is no part of what the material has cost.

What is worked out from the ledger, and what is not:

* `ordered`, `received`, `cancelled` - the plain totals.
* `net_ordered` = ordered less cancelled, and `awaiting_delivery` = net_ordered less
  received.
  Both come only from the ledger, so they need no agreement about rates or budgets.
* What was ordered before this system was used (`opening.py`) is part of `ordered`, and is
  not awaited.
* **No remaining budget and no approved-scope value.** Which rate those use is still open
  (BRG-M6), so no such figure is worked out anywhere.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

LEDGER_KINDS = ("ordered", "received", "cancelled")
PRICE_PAGE = 50
MAX_PRICE_PAGE = 200


# Leaves out the price of an order line that was cancelled (`p` is the price row).
_IN_FORCE = (
    " AND NOT EXISTS (SELECT 1 FROM material_quantity_ledger q"
    " WHERE q.org_id = p.org_id AND q.source_module = p.source_module AND q.kind = 'cancelled'"
    " AND q.source_event_id = regexp_replace(p.source_event_id, '\\:price$', '\\:cancelled'))"
)


class InvalidMovement(ValueError):
    """A module reported a quantity or a price that cannot be stored."""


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


def _cancels_nothing(db: Session, module: str, event: str) -> bool:
    """Is this the cancellation of an order line that was never counted here?"""
    line = event.removesuffix(":cancelled")
    if line == event:
        return False  # not named after an order line, so there is nothing to look for
    return not db.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM material_quantity_ledger"
            " WHERE org_id = app_current_org() AND source_module = :module"
            " AND source_event_id = :event AND kind = 'ordered')"
        ),
        {"module": module, "event": f"{line}:ordered"},
    )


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
    """Record one movement against a material on a project.

    Returns True when it was stored, and False when that event was already counted or
    cancels an order that never was. The row is written in the caller's own transaction, so
    the quantity appears only if the order or receipt that caused it was saved too.
    """
    if kind not in LEDGER_KINDS:
        raise InvalidMovement(f"kind must be one of {', '.join(LEDGER_KINDS)}")
    module, event = _event(source_module, source_event_id)
    if kind == "cancelled" and _cancels_nothing(db, module, event):
        return False
    result = db.execute(
        text(
            "INSERT INTO material_quantity_ledger (id, org_id, project_line_id, kind, qty,"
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
    """The totals for one material on one project, as text so the decimals are exact."""
    row = db.execute(
        text(
            "SELECT"
            " coalesce(sum(qty) FILTER (WHERE kind = 'ordered'), 0) AS ordered,"
            " coalesce(sum(qty) FILTER (WHERE kind = 'received'), 0) AS received,"
            " coalesce(sum(qty) FILTER (WHERE kind = 'cancelled'), 0) AS cancelled,"
            " coalesce((SELECT ordered_qty FROM material_openings"
            "  WHERE project_line_id = :line), 0) AS before"
            " FROM material_quantity_ledger"
            " WHERE org_id = app_current_org() AND project_line_id = :line"
        ),
        {"line": project_line_id},
    ).one()
    before = Decimal(row.before)  # ordered, and delivered, before this system was used
    ordered = Decimal(row.ordered) + before
    received = Decimal(row.received)
    cancelled = Decimal(row.cancelled)
    net = ordered - cancelled
    return {
        "ordered": str(ordered),
        "received": str(received),
        "cancelled": str(cancelled),
        "net_ordered": str(net),
        "awaiting_delivery": str(net - before - received),
    }


def approved_left(db: Session, project_line_id: uuid.UUID) -> Decimal | None:
    """How much of a material's approved quantity on a project is not ordered yet, or None
    when no approved quantity is set (then there is no limit).

    Anyone who is about to order against the line calls this inside the ordering
    transaction: it holds the line until that transaction ends, so two orders placed at
    the same moment cannot both take the same last quantity.
    """
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"materials:line:{project_line_id}"},
    )
    approved = db.scalar(
        text(
            "SELECT approved_qty FROM material_project_lines"
            " WHERE org_id = app_current_org() AND id = :line"
        ),
        {"line": project_line_id},
    )
    if approved is None:
        return None
    return Decimal(approved) - Decimal(quantities(db, project_line_id)["net_ordered"])


def movements(db: Session, project_line_id: uuid.UUID, *, limit: int = 50) -> list[dict[str, Any]]:
    """The movements behind those totals, newest first."""
    rows = (
        db.execute(
            text(
                "SELECT id, kind, qty, source_module, source_event_id, recorded_at"
                " FROM material_quantity_ledger"
                " WHERE org_id = app_current_org() AND project_line_id = :line"
                " ORDER BY recorded_at DESC, id DESC LIMIT :n"
            ),
            {"line": project_line_id, "n": max(1, min(limit, 200))},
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


# -- what a material has cost ------------------------------------------------------------


def record_price(
    db: Session,
    *,
    org_id: uuid.UUID,
    item_id: uuid.UUID,
    unit_rate_paise: int,
    source_module: str,
    source_event_id: str,
    project_id: uuid.UUID | None = None,
    po_ref: str | None = None,
) -> bool:
    """Record what a material cost on one order (BRG-M7: only orders raised in the suite).

    Returns True when it was stored, False when that event was already recorded.
    """
    module, event = _event(source_module, source_event_id)
    if isinstance(unit_rate_paise, bool) or not isinstance(unit_rate_paise, int):
        raise InvalidMovement("unit_rate_paise must be a whole number of paise")
    if unit_rate_paise < 0:
        raise InvalidMovement("unit_rate_paise cannot be negative")
    result = db.execute(
        text(
            "INSERT INTO material_price_history (id, org_id, item_id, project_id,"
            " unit_rate_paise, po_ref, source_module, source_event_id)"
            " VALUES (:id, :o, :item, :p, :rate, :ref, :module, :event)"
            " ON CONFLICT (org_id, source_event_id) DO NOTHING"
        ),
        {
            "id": uuid.uuid4(),
            "o": org_id,
            "item": item_id,
            "p": project_id,
            "rate": unit_rate_paise,
            "ref": (po_ref or None) and po_ref[:64],
            "module": module,
            "event": event,
        },
    )
    return bool(getattr(result, "rowcount", 0))


def price_history(db: Session, item_id: uuid.UUID, *, limit: int = PRICE_PAGE) -> dict[str, Any]:
    """What this material has cost, newest first, with the last price and the average.
    Cancelled orders are left out."""
    rows = (
        db.execute(
            text(
                "SELECT id, project_id, unit_rate_paise, po_ref, source_module,"  # noqa: S608
                " recorded_at FROM material_price_history p"
                f" WHERE org_id = app_current_org() AND item_id = :i{_IN_FORCE}"
                " ORDER BY recorded_at DESC, id DESC LIMIT :n"
            ),
            {"i": item_id, "n": max(1, min(limit, MAX_PRICE_PAGE))},
        )
        .mappings()
        .all()
    )
    totals = db.execute(
        text(
            "SELECT count(*) AS purchases, min(unit_rate_paise) AS lowest,"  # noqa: S608
            " max(unit_rate_paise) AS highest, avg(unit_rate_paise) AS average"
            " FROM material_price_history p"
            f" WHERE org_id = app_current_org() AND item_id = :i{_IN_FORCE}"
        ),
        {"i": item_id},
    ).one()
    return {
        "purchases": [
            {
                "id": str(r["id"]),
                "project_id": str(r["project_id"]) if r["project_id"] else None,
                "unit_rate_paise": r["unit_rate_paise"],
                "po_ref": r["po_ref"],
                "source_module": r["source_module"],
                "recorded_at": r["recorded_at"],
            }
            for r in rows
        ],
        "count": int(totals.purchases),
        "last_rate_paise": rows[0]["unit_rate_paise"] if rows else None,
        "lowest_rate_paise": totals.lowest,
        "highest_rate_paise": totals.highest,
        # Rounded to whole paise; no rate conversion and no budget figure is worked out.
        "average_rate_paise": round(float(totals.average)) if totals.average else None,
    }
