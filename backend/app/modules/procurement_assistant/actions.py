"""The small things the assistant may do for a person, and only after they say yes.

Founder, 29 Dec 2026: the assistant may also do small tasks, once the person has confirmed.
Four rules keep that small:

- **The list is closed.** Three tasks, each one a person can already do on that module's
  own screen and none of which approves, awards, orders or pays. Those stay a person's own
  act (`ai-architecture.md`, hard rule 1), so they are not here to be switched on.
- **The powers are the person's own.** The owning module's licence and permission are
  checked when the task is prepared and again when it is confirmed.
- **What is confirmed is what was shown.** Preparing a task runs it for real inside a
  savepoint and undoes it, so the preview is the owning module's own answer and any refusal
  comes before the question. Confirming runs it again and stops if the result has changed.
- **Yes counts once**, for a short time, and only from the person who was asked.

This registry is separate from `sources` on purpose: nothing that answers a question can
reach something that writes.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.principal import Principal
from app.modules.procurement_assistant.sources import Reads
from app.platform.audit.public import record
from app.platform.entitlements.public import available_capabilities

VALID_MINUTES = 15
MAX_LISTED = 100

Line = tuple[str, Any, str]  # label, value, type


class _Inputs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DraftRequisition(_Inputs):
    project_id: uuid.UUID
    item_id: uuid.UUID
    quantity: Decimal = Field(gt=0, max_digits=18, decimal_places=3)
    required_by: dt.date
    department_id: uuid.UUID | None = None
    priority: Literal["critical", "urgent", "normal"] = "normal"
    # BR-203: why buy although the project already holds enough.
    stock_justification: str | None = Field(default=None, min_length=3, max_length=500)


class RemindVendors(_Inputs):
    rfq_id: uuid.UUID


class TellEngineering(_Inputs):
    plan_item_id: uuid.UUID


@dataclass(frozen=True)
class Action:
    id: str
    text: str
    effect: str  # what a yes will and will not do, in words
    inputs: type[_Inputs]
    pattern: re.Pattern[str]
    describe: Callable[[dict[str, Any]], list[Line]]
    subject: tuple[str, str]  # what it touched: its type, and where its id is


def _requisition_lines(r: dict[str, Any]) -> list[Line]:
    return [
        ("Project", r["project_id"], "project"),
        ("Material", r["description"], "text"),
        ("Quantity", r["quantity"], "quantity"),
        ("Unit", r["uom"], "text"),
        ("Required by", r["required_by"], "date"),
        ("Priority", r["priority"], "text"),
        ("Estimated value", r["estimated_value_paise"], "paise"),
        ("Already in stock", r["stock_on_hand"], "quantity"),
        ("Reason to buy anyway", r["stock_justification"], "text"),
    ]


def _reminder_lines(r: dict[str, Any]) -> list[Line]:
    return [
        ("RFQ", r["number"], "text"),
        ("Project", r["project_id"], "project"),
        ("Material or service", r["description"], "text"),
        ("Quotation deadline", r["quotation_deadline"], "date"),
        ("Vendors to remind", len(r["vendors"]), "integer"),
    ]


def _notice_lines(r: dict[str, Any]) -> list[Line]:
    return [("Message", r["message"], "text"), ("People to tell", r["recipients"], "integer")]


ACTIONS: tuple[Action, ...] = (
    Action(
        "draft_requisition",
        "Prepare a requisition",
        "Saves a draft requisition in your name. It is not sent for approval: you check it"
        " and submit it yourself.",
        DraftRequisition,
        re.compile(r"\brequisitions?\b", re.IGNORECASE),
        _requisition_lines,
        ("requisition", "id"),
    ),
    Action(
        "remind_vendors",
        "Remind the vendors on an RFQ",
        "Marks the RFQ as reminded in every invited vendor's portal. No email or SMS is sent.",
        RemindVendors,
        re.compile(r"\b(remind\w*|chase|notify)\b.*\b(rfqs?|quot\w*)", re.IGNORECASE),
        _reminder_lines,
        ("rfq", "id"),
    ),
    Action(
        "tell_engineering",
        "Tell engineering a material is due to be procured",
        "Sends this message to the in-app inbox of everybody on the project's team.",
        TellEngineering,
        re.compile(r"\b(remind\w*|tell|notify)\b.*\b(engineer\w*|project team)\b", re.IGNORECASE),
        _notice_lines,
        ("plan_item", "plan_item_id"),
    ),
)
BY_ID = {a.id: a for a in ACTIONS}


# -- the doors, wired by `app.main` -----------------------------------------------------------


@dataclass(frozen=True)
class Door:
    run: Callable[..., dict[str, Any]]
    capability: str
    permissions: frozenset[str]  # any one opens it, as on the owning module's own screen


_doors: dict[str, Door] = {}


def register_action(
    name: str, run: Callable[..., dict[str, Any]], *, capability: str, permissions: set[str]
) -> None:
    if name not in BY_ID:
        raise ValueError(f"unknown assistant action {name!r}")
    if not permissions:
        raise ValueError("an action needs the permission of the module it belongs to")
    _doors[name] = Door(run, capability, frozenset(permissions))


def doors() -> dict[str, Door]:
    return dict(_doors)


def offered(db: Session, actor: Principal) -> list[Action]:
    licensed = available_capabilities(db, actor.org_id)
    return [
        a
        for a in ACTIONS
        if (door := _doors.get(a.id))
        and door.capability in licensed
        and door.permissions & actor.permissions
    ]


def _open(db: Session, actor: Principal, action_id: str) -> Action:
    """404 for a task that is not theirs, whether the licence or the permission is missing."""
    action = next((a for a in offered(db, actor) if a.id == action_id), None)
    if action is None:
        raise NotAvailable()
    return action


def brief(action: Action) -> dict[str, Any]:
    return {
        "id": action.id,
        "text": action.text,
        "effect": action.effect,
        "inputs": action.inputs.model_json_schema(),
    }


def suggested(db: Session, actor: Principal, asked: str) -> list[dict[str, Any]]:
    """The tasks an instruction seems to ask for. Nothing is prepared from words alone: the
    person still picks what it is about, except an RFQ they named by its number."""
    out = []
    for action in offered(db, actor):
        if not action.pattern.search(asked):
            continue
        filled: dict[str, str] = {}
        if action.id == "remind_vendors":
            named = [
                r["id"]
                for r in Reads(db, actor).get("rfqs") or []
                if re.search(rf"(?<![\w-]){re.escape(r['number'])}(?![\w-])", asked, re.IGNORECASE)
            ]
            if len(named) == 1:
                filled["rfq_id"] = named[0]
        out.append({**brief(action), "filled": filled})
    return out


# -- prepare, confirm, decline ----------------------------------------------------------------


def _digest(lines: list[Line]) -> str:
    return hashlib.sha256(json.dumps(lines, default=str).encode()).hexdigest()


def _shown(db: Session, actor: Principal, lines: list[Line]) -> list[dict[str, Any]]:
    codes = {p["id"]: p["code"] for p in Reads(db, actor).get("projects") or []}
    return [
        {
            "label": label,
            "value": codes.get(str(value)) if kind == "project" else value,
            "type": "text" if kind == "project" else kind,
        }
        for label, value, kind in lines
        if value is not None
    ]


def _view(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "action": row.action,
        "status": row.status,
        "prepared_at": row.prepared_at.isoformat(),
        "valid_until": row.valid_until.isoformat(),
        "settled_at": row.settled_at.isoformat() if row.settled_at else None,
        "subject_type": row.subject_type,
        "subject_id": row.subject_id,
    }


_COLUMNS = (
    "id, action, status, inputs, shown_digest, prepared_at, valid_until, settled_at,"
    " subject_type, subject_id"
)


def prepare(
    db: Session, actor: Principal, action_id: str, inputs: dict[str, Any]
) -> dict[str, Any]:
    """Show exactly what a yes would do. Nothing is done: the run is undone here."""
    action = _open(db, actor, action_id)
    values = action.inputs.model_validate(inputs)
    trial = db.begin_nested()
    try:
        lines = action.describe(_doors[action_id].run(db, actor, values))
    finally:
        trial.rollback()
    row = db.execute(
        text(
            "INSERT INTO assistant_actions (id, org_id, user_id, action, inputs, shown_digest,"  # noqa: S608
            " valid_until) VALUES (:id, :o, :u, :a, CAST(:i AS jsonb), :d,"
            f" now() + make_interval(mins => :m)) RETURNING {_COLUMNS}"
        ),
        {
            "id": uuid.uuid4(),
            "o": actor.org_id,
            "u": actor.user_id,
            "a": action_id,
            "i": values.model_dump_json(),
            "d": _digest(lines),
            "m": VALID_MINUTES,
        },
    ).one()
    return {
        **_view(row),
        "text": action.text,
        "effect": action.effect,
        "preview": _shown(db, actor, lines),
        "label": "deterministic",
    }


def _waiting(db: Session, proposal_id: uuid.UUID) -> Any:
    """Row-level security returns only the person's own. Locked, so that two clicks at
    once are still one yes."""
    row = db.execute(
        text(
            f"SELECT {_COLUMNS}, valid_until < now() AS expired FROM assistant_actions"  # noqa: S608
            " WHERE id = :id FOR UPDATE"
        ),
        {"id": proposal_id},
    ).one_or_none()
    if row is None:
        raise NotAvailable()
    if row.status != "waiting":
        raise Conflict(f"this was already {row.status}")
    return row


def _settle(
    db: Session, proposal_id: uuid.UUID, status: str, subject: tuple[str, str] | None
) -> Any:
    return db.execute(
        text(
            "UPDATE assistant_actions SET status = :s, settled_at = now(),"  # noqa: S608
            f" subject_type = :t, subject_id = :i WHERE id = :id RETURNING {_COLUMNS}"
        ),
        {
            "s": status,
            "t": subject[0] if subject else None,
            "i": subject[1] if subject else None,
            "id": proposal_id,
        },
    ).one()


def confirm(db: Session, actor: Principal, proposal_id: uuid.UUID) -> dict[str, Any]:
    """The person's yes. The task is done once, as them, through the owning module."""
    row = _waiting(db, proposal_id)
    if row.expired:
        raise Conflict("this was prepared too long ago; prepare it again and check it")
    action = _open(db, actor, row.action)
    result = _doors[action.id].run(db, actor, action.inputs.model_validate(row.inputs))
    lines = action.describe(result)
    if _digest(lines) != row.shown_digest:
        # Raising undoes the run with the rest of the transaction.
        raise Conflict("something changed since you were shown this; prepare it again")
    subject = (action.subject[0], str(result[action.subject[1]]))
    # The owning module has recorded the act as the person's. This adds how it came about.
    record(
        db,
        org_id=actor.org_id,
        action="procurement_assistant.action_confirmed",
        actor_user_id=actor.user_id,
        subject_type=subject[0],
        subject_id=subject[1],
        data={"action": action.id, "proposal_id": str(proposal_id)},
    )
    return {
        **_view(_settle(db, proposal_id, "done", subject)),
        "text": action.text,
        "result": _shown(db, actor, lines),
        "label": "deterministic",
    }


def decline(db: Session, proposal_id: uuid.UUID) -> dict[str, Any]:
    _waiting(db, proposal_id)
    return _view(_settle(db, proposal_id, "declined", None))


def listing(db: Session) -> list[dict[str, Any]]:
    """What this person was asked about and what they said, newest first."""
    rows = db.execute(
        text(
            f"SELECT {_COLUMNS} FROM assistant_actions"  # noqa: S608 - fixed column list
            " ORDER BY prepared_at DESC LIMIT :n"
        ),
        {"n": MAX_LISTED},
    ).all()
    return [_view(r) for r in rows]
