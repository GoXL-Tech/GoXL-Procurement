"""Leave hand-over of approvals (founder decision W6, 10 Dec 2026).

"Who approves when the approver is on leave? The company. The approver informs the
company, and the company hands over the approvals for those days to someone else."

The company (whoever may set up the approval rules, `workflow.setup`: the Super Admin by
default) records a hand-over: whose approvals, to whom, from which day to which day, and
why. On those days the stand-in may act on any step the absent person could act on, as
that person would: the same role, the same projects. The step records both names (who
pressed the button, and for whom).

What a hand-over never changes:
* W5 - one person never approves two steps of the same request. The stand-in may not
  decide a step if they, or the person they stand in for, already approved another step of
  that request; and a step decided for someone counts as theirs.
* Nobody approves their own request, directly or through a hand-over.
* A hand-over is not passed on: the stand-in acts only on the absent person's own roles,
  never on approvals handed to the absent person by somebody else.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.principal import Principal
from app.platform.audit.public import record
from app.platform.identity.public import user_status


class InvalidDelegation(ValueError):
    pass


def today() -> date:
    return date.today()


def standing_in_for(db: Session, user_id: uuid.UUID, on: date | None = None) -> list[uuid.UUID]:
    """Whose approvals this person holds today (through a live hand-over)."""
    rows = db.execute(
        text(
            "SELECT from_user_id FROM approval_delegations WHERE to_user_id = :u"
            " AND cancelled_at IS NULL AND starts_on <= :d AND ends_on >= :d"
            " ORDER BY created_at"
        ),
        {"u": user_id, "d": on or today()},
    )
    return [r.from_user_id for r in rows]


def stand_ins(db: Session, user_ids: list[uuid.UUID], on: date | None = None) -> list[uuid.UUID]:
    """Who holds the approvals of these people today (for the "waiting for you" alert)."""
    if not user_ids:
        return []
    rows = db.execute(
        text(
            "SELECT DISTINCT to_user_id FROM approval_delegations"
            " WHERE from_user_id = ANY(CAST(:ids AS uuid[])) AND cancelled_at IS NULL"
            " AND starts_on <= :d AND ends_on >= :d"
        ),
        {"ids": [str(u) for u in user_ids], "d": on or today()},
    )
    return [r.to_user_id for r in rows]


def _colleague(db: Session, user_id: uuid.UUID, who: str) -> None:
    status = user_status(db, user_id)
    if status is None:
        raise NotAvailable()
    if status != "active":
        raise InvalidDelegation(f"the {who} must be an active user of this company")


def _view(row: Any) -> dict[str, Any]:
    d = dict(row._mapping)
    for k in ("id", "from_user_id", "to_user_id", "created_by", "cancelled_by"):
        d[k] = str(d[k]) if d[k] else None
    for k in ("starts_on", "ends_on"):
        d[k] = d[k].isoformat()
    for k in ("created_at", "cancelled_at"):
        d[k] = d[k].isoformat() if d[k] else None
    t = today()
    d["status"] = (
        "cancelled"
        if row.cancelled_at
        else "ended"
        if row.ends_on < t
        else "upcoming"
        if row.starts_on > t
        else "active"
    )
    return d


COLUMNS = (
    "id, from_user_id, to_user_id, starts_on, ends_on, reason, created_by, created_at,"
    " cancelled_by, cancelled_at"
)


def create(
    db: Session,
    actor: Principal,
    *,
    from_user_id: uuid.UUID,
    to_user_id: uuid.UUID,
    starts_on: date,
    ends_on: date,
    reason: str | None,
) -> dict[str, Any]:
    if from_user_id == to_user_id:
        raise InvalidDelegation("hand the approvals to someone else")
    if ends_on < starts_on:
        raise InvalidDelegation("the last day cannot be before the first day")
    if ends_on < today():
        raise InvalidDelegation("these days are already over")
    _colleague(db, from_user_id, "person on leave")
    _colleague(db, to_user_id, "stand-in")
    overlap = db.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM approval_delegations WHERE from_user_id = :f"
            " AND cancelled_at IS NULL AND starts_on <= :e AND ends_on >= :s)"
        ),
        {"f": from_user_id, "s": starts_on, "e": ends_on},
    )
    if overlap:
        raise Conflict("this person's approvals are already handed over for some of these days")
    away = db.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM approval_delegations WHERE from_user_id = :t"
            " AND cancelled_at IS NULL AND starts_on <= :e AND ends_on >= :s)"
        ),
        {"t": to_user_id, "s": starts_on, "e": ends_on},
    )
    if away:
        raise Conflict("the stand-in is on leave on some of these days")
    did = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO approval_delegations (id, org_id, from_user_id, to_user_id, starts_on,"
            " ends_on, reason, created_by) VALUES (:id, :o, :f, :t, :s, :e, :r, :u)"
        ),
        {
            "id": did,
            "o": actor.org_id,
            "f": from_user_id,
            "t": to_user_id,
            "s": starts_on,
            "e": ends_on,
            "r": (reason or "").strip()[:500] or None,
            "u": actor.user_id,
        },
    )
    record(
        db,
        org_id=actor.org_id,
        action="workflow.approvals_handed_over",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="approval_delegation",
        subject_id=str(did),
        data={
            "from": str(from_user_id),
            "to": str(to_user_id),
            "starts_on": starts_on.isoformat(),
            "ends_on": ends_on.isoformat(),
        },
    )
    return get(db, did)


def get(db: Session, delegation_id: uuid.UUID) -> dict[str, Any]:
    row = db.execute(
        text(f"SELECT {COLUMNS} FROM approval_delegations WHERE id = :id"),  # noqa: S608
        {"id": delegation_id},
    ).one_or_none()
    if row is None:
        raise NotAvailable()
    return _view(row)


def listing(db: Session, *, user_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    """Every hand-over (the company), or only those given by or to one person."""
    rows = db.execute(
        text(
            f"SELECT {COLUMNS} FROM approval_delegations"  # noqa: S608
            " WHERE CAST(:u AS uuid) IS NULL OR from_user_id = :u OR to_user_id = :u"
            " ORDER BY starts_on DESC, created_at DESC"
        ),
        {"u": user_id},
    ).all()
    return [_view(r) for r in rows]


def cancel(db: Session, actor: Principal, delegation_id: uuid.UUID) -> dict[str, Any]:
    current = get(db, delegation_id)
    if current["status"] in ("cancelled", "ended"):
        raise Conflict(f"this hand-over has {current['status']}")
    db.execute(
        text(
            "UPDATE approval_delegations SET cancelled_by = :u, cancelled_at = now() WHERE id = :id"
        ),
        {"u": actor.user_id, "id": delegation_id},
    )
    record(
        db,
        org_id=actor.org_id,
        action="workflow.handover_cancelled",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="approval_delegation",
        subject_id=str(delegation_id),
        data={},
    )
    return get(db, delegation_id)
