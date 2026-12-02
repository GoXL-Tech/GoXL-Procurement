"""Approval alerts, sent through the Notification Center's public interface.

Instant (in-app, in the same transaction as the approval change):
- a step becomes current -> everyone who can act on it ("waiting for your approval");
  when nobody holds the role -> the company's Super Admins;
- the request is approved, rejected or sent back -> the raiser; withdrawn by someone
  else (the Super Admin) -> the raiser.

Reminders (Notification Center "Upcoming events", event type `approval`): a step still
waiting after the company's "approval age" lead time (default 2 days) is offered as a
reminder to the same people, high priority once it has waited twice that long. The
company's reminder rules decide whether and on which channels it is sent.

This module only reads its own tables; the Notification Center stores and delivers.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.platform.access.public import SUPER_ADMIN, role_holders
from app.platform.notifications.public import (
    Recipient,
    ReminderEvent,
    ScanContext,
    notify_many,
    register_source,
)

MODULE = "workflow"
EVENT = "approval"
IST = ZoneInfo("Asia/Kolkata")
LADDER_NAMES = {"requisition": "Requisition", "order": "Order", "payment": "Payment"}


def rupees(paise: int) -> str:
    """Indian grouping: 80000000 paise -> '₹8,00,000'."""
    whole, part = divmod(int(paise), 100)
    digits = str(whole)
    head, tail = digits[:-3], digits[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    text_ = ",".join([*groups, tail]) if groups else tail
    return f"₹{text_}" + (f".{part:02d}" if part else "")


def role_name(role: str) -> str:
    return role.replace("_", " ").title().replace("Ceo", "CEO").replace("In Charge", "in-charge")


def _what(req: Any) -> str:
    name = req.title or f"{req.subject_type} {req.subject_id}"
    return (
        f"{LADDER_NAMES.get(req.ladder, req.ladder)} approval: {name} ({rupees(req.amount_paise)})"
    )


def _link(req: Any) -> str:
    return f"/approvals/{req.id}"


def _super_admins(db: Session, exclude: Sequence[uuid.UUID]) -> list[uuid.UUID]:
    return [u for u in role_holders(db, SUPER_ADMIN) if u not in exclude]


def step_waiting(
    db: Session, req: Any, step_no: int, role: str, approvers: Sequence[uuid.UUID]
) -> None:
    common = {
        "org_id": req.org_id,
        "source_module": MODULE,
        "event_type": EVENT,
        "kind": "action",
        "subject_type": "approval_request",
        "subject_id": str(req.id),
        "link_path": _link(req),
    }
    key = f"wf:{req.id}:{req.round}:{step_no}"
    if approvers:
        notify_many(
            db,
            recipient_user_ids=list(approvers),
            title="Waiting for your approval",
            body=f"{_what(req)}. Step {step_no}: {role_name(role)}.",
            dedupe_key=key,
            **common,
        )
        return
    admins = _super_admins(db, [req.raised_by])
    if admins:
        notify_many(
            db,
            recipient_user_ids=admins,
            title="Nobody can approve this step",
            body=(
                f"{_what(req)}. Step {step_no} needs a {role_name(role)}, and nobody in the"
                " company holds that role. You can approve it, or give someone the role."
            ),
            dedupe_key=key + ":none",
            **{**common, "kind": "alert"},
        )


OUTCOMES = {
    "approved": ("info", "Your request was approved"),
    "rejected": ("alert", "Your request was rejected"),
    "clarification_requested": ("action", "A question about your request"),
    "withdrawn": ("info", "Your request was withdrawn"),
}


def decided(db: Session, req: Any, outcome: str, actor: uuid.UUID | None, note: str | None) -> None:
    if outcome not in OUTCOMES or actor == req.raised_by:
        return  # the raiser does not need an alert about their own action
    kind, title = OUTCOMES[outcome]
    body = _what(req) + "."
    if note:
        body += f' Comment: "{note}"'
    if outcome == "clarification_requested":
        body += " Answer it and resubmit."
    notify_many(
        db,
        org_id=req.org_id,
        recipient_user_ids=[req.raised_by],
        source_module=MODULE,
        event_type=EVENT,
        title=title,
        body=body,
        kind=kind,
        subject_type="approval_request",
        subject_id=str(req.id),
        link_path=_link(req),
        dedupe_key=f"wf:{req.id}:{req.round}:{outcome}",
    )


# -- reminders for approvals that have waited too long ------------------------------------


def _reminders(db: Session, ctx: ScanContext) -> Sequence[ReminderEvent]:
    from app.platform.workflow.service import holders_for

    lead = max(0, int(ctx.lead_days.get("approval", 2)))
    rows = db.execute(
        text(
            "SELECT r.id, r.org_id, r.ladder, r.title, r.subject_type, r.subject_id,"
            " r.amount_paise, r.project_id, r.raised_by, r.round, s.step_no, s.role,"
            " s.project_scoped, (SELECT max(a.created_at) FROM approval_actions a"
            "   WHERE a.request_id = r.id AND a.round = r.round) AS since"
            " FROM approval_requests r JOIN approval_steps s ON s.request_id = r.id"
            " AND s.round = r.round AND s.status = 'pending' WHERE r.status = 'pending'"
            " ORDER BY r.created_at"
        )
    ).all()
    out: list[ReminderEvent] = []
    for row in rows:
        waited = (ctx.today - row.since.astimezone(IST).date()).days
        if waited < lead:
            continue
        people = holders_for(db, row.role, row.project_scoped, row.project_id, row.raised_by)
        if not people:
            people = _super_admins(db, [row.raised_by])
        if not people:
            continue
        out.append(
            ReminderEvent(
                kind=EVENT,
                key=f"approval:{row.id}:{row.round}:{row.step_no}:{ctx.today.isoformat()}",
                title=f"Approval waiting {waited} day{'s' if waited != 1 else ''}",
                message=f"{_what(row)}. Step {row.step_no}: {role_name(row.role)}.",
                recipients=tuple(Recipient("user", str(u)) for u in people),
                priority="high" if waited >= max(1, 2 * lead) else "medium",
                due_date=row.since.astimezone(IST).date() + dt.timedelta(days=lead),
                reference=str(row.id),
                channels=("inapp", "email"),
            )
        )
    return out


register_source(MODULE, (EVENT,), _reminders)
