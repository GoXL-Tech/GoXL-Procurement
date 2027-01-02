"""The standard terms printed on every purchase order. An order keeps those it was issued
with (`purchase_orders.terms`), so changing them here changes only later orders."""

from __future__ import annotations

import json
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.platform.audit.public import record

FIELDS = ("warranty", "late_delivery", "inspection", "delivery", "other")


def standard(db: Session) -> dict[str, str]:
    found = db.scalar(text("SELECT terms FROM purchase_order_terms"))
    return dict(found) if found else {}


def put(db: Session, actor: Principal, given: dict[str, str | None]) -> dict[str, str]:
    kept = {k: v.strip() for k in FIELDS if (v := given.get(k)) and v.strip()}
    db.execute(
        text(
            "INSERT INTO purchase_order_terms (org_id, terms, updated_by)"
            " VALUES (:o, CAST(:t AS jsonb), :u) ON CONFLICT (org_id) DO UPDATE"
            " SET terms = EXCLUDED.terms, updated_by = EXCLUDED.updated_by, updated_at = now()"
        ),
        {"o": actor.org_id, "t": json.dumps(kept), "u": actor.user_id},
    )
    record(
        db,
        org_id=actor.org_id,
        action="purchase_orders.terms_changed",
        actor_user_id=actor.user_id,
        subject_type="purchase_order_terms",
        subject_id=str(actor.org_id),
        data={"ref": "Standard terms", "note": "Terms printed on new purchase orders changed"},
    )
    return kept


def keep_on(db: Session, po_id: uuid.UUID) -> None:
    """Copy today's terms on to an order that is being issued."""
    db.execute(
        text("UPDATE purchase_orders SET terms = CAST(:t AS jsonb) WHERE id = :p"),
        {"t": json.dumps(standard(db)), "p": po_id},
    )
