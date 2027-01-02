"""What a project had ordered of a material before this system was used: typed in once.

It counts as ordered, so the approved quantity does not look untouched on the first day, and
as delivered, so nothing is shown as still to arrive.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.modules.materials.service import ensure_project, project_line_id
from app.platform.audit.public import record


def openings(db: Session) -> dict[str, dict[str, Any]]:
    """By project line id, for the whole company: the quantity and its value ex-GST."""
    rows = db.execute(
        text("SELECT project_line_id, ordered_qty, value_paise FROM material_openings")
    )
    return {
        str(r.project_line_id): {"qty": Decimal(r.ordered_qty), "value_paise": int(r.value_paise)}
        for r in rows
    }


def set_opening(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID,
    item_id: uuid.UUID,
    *,
    ordered_qty: Decimal,
    value_paise: int,
) -> dict[str, Any]:
    ensure_project(db, actor, project_id)
    line = project_line_id(db, project_id, item_id)
    db.execute(
        text(
            "INSERT INTO material_openings (project_line_id, org_id, ordered_qty, value_paise,"
            " updated_by) VALUES (:l, :o, :q, :v, :u)"
            " ON CONFLICT (project_line_id) DO UPDATE SET ordered_qty = excluded.ordered_qty,"
            " value_paise = excluded.value_paise, updated_by = excluded.updated_by,"
            " updated_at = now()"
        ),
        {"l": line, "o": actor.org_id, "q": ordered_qty, "v": value_paise, "u": actor.user_id},
    )
    record(
        db,
        org_id=actor.org_id,
        action="materials.opening_set",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="project_line",
        subject_id=str(line),
        data={"ordered_qty": str(ordered_qty), "value_paise": value_paise},
    )
    return {"ordered_qty": str(ordered_qty), "value_paise": value_paise}
