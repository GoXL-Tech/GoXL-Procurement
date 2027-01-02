"""What a project had bought before this system was used: totals, typed in once.

They are added to the orders made here, so that a budget does not look unspent on the first
day. Values are ex-GST, as budgets are.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict
from app.core.principal import Principal
from app.platform.audit.public import record

_COLUMNS = "project_id, orders, committed_paise, received_paise, saving_paise, by_month"


def openings(db: Session) -> dict[str, dict[str, Any]]:
    """By project id, for the whole company: a roll-up narrows it to the person's projects."""
    rows = db.execute(text(f"SELECT {_COLUMNS} FROM capex_openings"))  # noqa: S608 - fixed
    return {str(r.project_id): _view(r) for r in rows}


def _view(row: Any) -> dict[str, Any]:
    return {
        "orders": row.orders,
        "committed_paise": row.committed_paise,
        "received_paise": row.received_paise,
        "saving_paise": row.saving_paise,
        "by_month": row.by_month,
    }


def set_opening(
    db: Session, actor: Principal, project_id: uuid.UUID, fields: dict[str, Any]
) -> dict[str, Any]:
    months = fields["by_month"]
    if len({m["month"] for m in months}) != len(months):
        raise Conflict("each month is given once")
    if sum(m["committed_paise"] for m in months) != fields["committed_paise"]:
        raise Conflict("the months must add up to the committed value")
    db.execute(
        text(
            "INSERT INTO capex_openings (project_id, org_id, orders, committed_paise,"
            " received_paise, saving_paise, by_month, updated_by)"
            " VALUES (:p, :o, :orders, :committed_paise, :received_paise, :saving_paise,"
            " CAST(:months AS jsonb), :u)"
            " ON CONFLICT (project_id) DO UPDATE SET orders = excluded.orders,"
            " committed_paise = excluded.committed_paise,"
            " received_paise = excluded.received_paise, saving_paise = excluded.saving_paise,"
            " by_month = excluded.by_month, updated_by = excluded.updated_by, updated_at = now()"
        ),
        {
            **fields,
            "p": project_id,
            "o": actor.org_id,
            "months": json.dumps(sorted(months, key=lambda m: str(m["month"]))),
            "u": actor.user_id,
        },
    )
    record(
        db,
        org_id=actor.org_id,
        action="capex.opening_set",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="project",
        subject_id=str(project_id),
        data={k: v for k, v in fields.items() if k != "by_month"},
    )
    return openings(db)[str(project_id)]
