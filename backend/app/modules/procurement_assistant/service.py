"""Asking, answering and the history of what was asked.

Asking changes nothing: a question is answered and kept, and no other record is touched. An
instruction can at most offer one of the small tasks in `actions.py`, which the person then
has to prepare and confirm.

What a person types ends in one of seven ways, all of them ordinary replies, not errors:

- `answered`       one question was recognised and it is open to this person;
- `unclear`        the words fit more than one question, so it asks which, and guesses at
                   neither;
- `needs_ai`       nothing recognised it, and there is no AI to ask in this installation;
- `not_open`       recognised, but not open to this person. It does not say whether the
                   licence or the permission is missing;
- `not_connected`  recognised, but nothing publishes the figure to the assistant yet;
- `action`         an instruction it can prepare for the person to confirm;
- `refused`        an instruction it cannot, or may not, carry out.

Where an AI provider is switched on, a typed question goes to it in two steps. It first
picks which of these same questions would answer it, knowing only their names. Those are then
read here, with the person's own rights, and it puts the figures found into words. So it
never reads anything itself, never sees what the person may not, and its words are shown
labelled `ai` above the figures they came from. If it fails, the rules above answer.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import NotAvailable
from app.core.principal import Principal
from app.modules.procurement_assistant import actions
from app.modules.procurement_assistant.questions import (
    ABSENT,
    BY_ID,
    INSTRUCTION,
    MAX_ROWS,
    QUESTIONS,
    Ask,
    Question,
)
from app.modules.procurement_assistant.sources import Reads
from app.platform.ai_gateway import public as ai
from app.platform.projects.public import require_visible

MODULE = "procurement_assistant"
CAPABILITY = "procurement_assistant.chat"
USE = "procurement_assistant.use"
MAX_CONVERSATIONS = 100

NEEDS_AI = (
    "I can only answer the questions listed here for now. Asking in your own words needs an"
    " AI provider, and none has been approved for this system yet."
)
NOT_OPEN = "This question is not open to you."
REFUSED = (
    "I cannot do that for you. I never approve, award, order or pay; please use its own screen."
)
CAN_DO = "I can prepare this for you. Nothing happens until you have seen it and confirmed."
UNCLEAR = "That could mean more than one question. Which one did you mean?"
NO_ADVICE = {
    "id": "recommendation",
    "reason": (
        "A recommended next step needs an approved AI provider. Until then the figures are"
        " given and the decision is yours."
    ),
}


def _offered(reads: Reads, q: Question) -> bool:
    return all(reads.open(name) for name in q.needs)


def _brief(q: Question) -> dict[str, str]:
    return {"id": q.id, "text": q.text}


def questions(db: Session, actor: Principal) -> dict[str, Any]:
    """What this person can ask. A question they cannot is left out, not greyed out: naming
    it would tell them which module the company has or has not bought."""
    reads = Reads(db, actor)
    return {
        "questions": [_brief(q) for q in QUESTIONS if _offered(reads, q)],
        "free_text": {"available": True, "reason": None}
        if ai.ready()
        else {"available": False, "reason": NEEDS_AI},
        "actions": [actions.brief(a) for a in actions.offered(db, actor)],
    }


# -- one question -----------------------------------------------------------------------------


def _projects(reads: Reads) -> dict[str, dict[str, Any]]:
    return {p["id"]: p for p in reads.get("projects") or []}


def _named_projects(asked: str, projects: dict[str, dict[str, Any]]) -> frozenset[str]:
    """The projects named in the question, by code or full name. Only projects this person
    may see are ever compared, so a name they may not see is simply not recognised."""

    def named(words: str) -> bool:
        return bool(re.search(rf"(?<!\w){re.escape(words)}(?!\w)", asked, re.IGNORECASE))

    return frozenset(i for i, p in projects.items() if named(p["code"]) or named(p["name"]))


def _reply(outcome: str, message: str, **more: Any) -> dict[str, Any]:
    return {
        "outcome": outcome,
        "message": message,
        "candidates": [],
        "actions": [],
        "answer": None,
        # Said by rule, unless `_with_ai` says otherwise: the screen shows which.
        "label": "deterministic",
        **more,
    }


def _answer(
    reads: Reads,
    q: Question,
    asked: str,
    project_id: uuid.UUID | None,
    chosen: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    projects = _projects(reads)
    scope = (
        frozenset({str(project_id)}) if project_id else chosen or _named_projects(asked, projects)
    )
    found = q.answer(Ask(reads, asked, scope or None, dt.date.today()))
    for row in found.rows:
        if "project_id" in row:
            project = projects.get(str(row["project_id"]))
            row["project"] = project["code"] if project else None
    if any("project_id" in r and r["project_id"] and not r["project"] for r in found.rows):
        found.without("projects")
    if not scope and any(key == "project" for key, _, _ in found.columns):
        # A project named but not recognised would otherwise pass unnoticed.
        found.notes.insert(0, "No project was picked, so this covers every project you may see.")
    return {
        # What it took the question to be, so a misreading is visible.
        "question": _brief(q),
        "projects": sorted(projects[i]["code"] for i in scope if i in projects) or None,
        "as_of": dt.datetime.now(dt.UTC).isoformat(),
        "summary": found.summary,
        "figures": found.figures,
        "columns": [{"key": k, "label": label, "type": kind} for k, label, kind in found.columns],
        "rows": found.rows[:MAX_ROWS],
        "total_rows": len(found.rows),
        "notes": found.notes,
        "not_available": [*found.not_available, NO_ADVICE],
    }


def _with_ai(
    db: Session, actor: Principal, reads: Reads, asked: str, project_id: uuid.UUID | None
) -> dict[str, Any] | None:
    """A typed question, answered in words from this person's own figures. None: no luck."""
    offered = {q.id: q for q in QUESTIONS if _offered(reads, q)}
    projects = _projects(reads)
    picked = ai.ask(
        db,
        capability="assistant.choose.v1",
        org_id=actor.org_id,
        user_id=actor.user_id,
        inputs={
            "question": asked,
            "reports": [_brief(q) for q in offered.values()],
            "projects": sorted(p["code"] for p in projects.values())[:200],
        },
    )
    if picked.output is None:
        return None
    # Only names it was given count: anything else it says is not a report or a project.
    ids = [i for i in dict.fromkeys(picked.output["question_ids"]) if i in offered][:3]
    if not ids:
        said = picked.output["reply"].strip()
        return _reply("answered", said, label="ai", note=picked.note) if said else None
    chosen = frozenset(i for i, p in projects.items() if p["code"] in picked.output["projects"])
    answers = [_answer(reads, offered[i], asked, project_id, chosen) for i in ids]
    for a in answers:
        a["not_available"] = [x for x in a["not_available"] if x is not NO_ADVICE]
    spoken = ai.ask(
        db,
        capability="assistant.answer.v1",
        org_id=actor.org_id,
        user_id=actor.user_id,
        inputs={"question": asked, "figures": ai.figures(answers)},
    )
    if spoken.output is None:
        return None
    return _reply(
        "answered",
        spoken.output["answer"],
        answer=answers[0],
        more_answers=answers[1:],
        label="ai",
        note=spoken.note,
    )


def _resolve(
    db: Session,
    actor: Principal,
    *,
    asked: str,
    question_id: str | None,
    project_id: uuid.UUID | None,
) -> dict[str, Any]:
    reads = Reads(db, actor)
    if question_id is not None:
        matches = [BY_ID[question_id]]
        absent: list[str] = []
    else:
        if INSTRUCTION.search(asked):
            tasks = actions.suggested(db, actor, asked)
            if tasks:
                return _reply("action", CAN_DO, actions=tasks)
            return _reply("refused", REFUSED)
        if ai.ready():
            told = _with_ai(db, actor, reads, asked, project_id)
            if told is not None:
                return told
        matches = [q for q in QUESTIONS if q.pattern.search(asked)]
        absent = [reason for p, reason in ABSENT.values() if p.search(asked)]

    if not matches:
        if absent:
            return _reply("not_connected", " ".join(absent))
        return _reply("needs_ai", NEEDS_AI)
    offered = [q for q in matches if _offered(reads, q)]
    if not offered:
        return _reply("not_open", NOT_OPEN)
    if len(matches) > 1 or absent:
        # Answering the half it knows would pass for an answer to the whole.
        return _reply("unclear", UNCLEAR, candidates=[_brief(q) for q in offered])
    q = offered[0]
    answer = _answer(reads, q, asked, project_id)
    return _reply("answered", answer["summary"], answer=answer)


# -- the history ------------------------------------------------------------------------------


def _conversation(db: Session, conversation_id: uuid.UUID) -> Any:
    """Row-level security returns only the asker's own, so anyone else's is a 404."""
    row = db.execute(
        text(
            "SELECT id, title, created_at, last_asked_at FROM assistant_conversations WHERE id = :c"
        ),
        {"c": conversation_id},
    ).one_or_none()
    if row is None:
        raise NotAvailable()
    return row


def _conversation_view(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "title": row.title,
        "created_at": row.created_at.isoformat(),
        "last_asked_at": row.last_asked_at.isoformat(),
    }


def _message_view(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "conversation_id": str(row.conversation_id),
        "asked": row.asked,
        "question_id": row.question_id,
        "project_id": str(row.project_id) if row.project_id else None,
        "outcome": row.outcome,
        "asked_at": row.asked_at.isoformat(),
    }


_MESSAGE = "id, conversation_id, asked, question_id, project_id, outcome, asked_at"


def ask(
    db: Session,
    actor: Principal,
    *,
    asked: str | None,
    question_id: str | None,
    project_id: uuid.UUID | None,
    conversation_id: uuid.UUID | None,
) -> dict[str, Any]:
    """Answer one question and keep the question. The answer is returned, never stored."""
    if project_id is not None:
        require_visible(db, actor, project_id)
    if conversation_id is not None:
        _conversation(db, conversation_id)
    words = asked if asked is not None else BY_ID[question_id or ""].text
    reply = _resolve(db, actor, asked=words, question_id=question_id, project_id=project_id)

    if conversation_id is None:
        conversation_id = uuid.uuid4()
        db.execute(
            text(
                "INSERT INTO assistant_conversations (id, org_id, user_id, title)"
                " VALUES (:id, :o, :u, :t)"
            ),
            {"id": conversation_id, "o": actor.org_id, "u": actor.user_id, "t": words[:120]},
        )
    else:
        db.execute(
            text("UPDATE assistant_conversations SET last_asked_at = now() WHERE id = :c"),
            {"c": conversation_id},
        )
    row = db.execute(
        text(
            "INSERT INTO assistant_messages"  # noqa: S608 - fixed column list
            " (id, org_id, user_id, conversation_id, asked, question_id, project_id, outcome)"
            " VALUES (:id, :o, :u, :c, :a, :q, :p, :out)"
            f" RETURNING {_MESSAGE}"
        ),
        {
            "id": uuid.uuid4(),
            "o": actor.org_id,
            "u": actor.user_id,
            "c": conversation_id,
            "a": words,
            "q": question_id,
            "p": project_id,
            "out": reply["outcome"],
        },
    ).one()
    return {"message": _message_view(row), "reply": reply}


def conversations(db: Session) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT id, title, created_at, last_asked_at FROM assistant_conversations"
            " ORDER BY last_asked_at DESC LIMIT :n"
        ),
        {"n": MAX_CONVERSATIONS},
    ).all()
    return [_conversation_view(r) for r in rows]


def conversation(db: Session, conversation_id: uuid.UUID) -> dict[str, Any]:
    """The questions of one conversation, in order. Each is answered again when opened."""
    head = _conversation(db, conversation_id)
    rows = db.execute(
        text(
            f"SELECT {_MESSAGE} FROM assistant_messages"  # noqa: S608 - fixed column list
            " WHERE conversation_id = :c ORDER BY asked_at"
        ),
        {"c": conversation_id},
    ).all()
    return {**_conversation_view(head), "messages": [_message_view(r) for r in rows]}


def answer_again(db: Session, actor: Principal, message_id: uuid.UUID) -> dict[str, Any]:
    """An earlier question, answered as things stand now and under today's permissions."""
    row = db.execute(
        text(f"SELECT {_MESSAGE} FROM assistant_messages WHERE id = :m"),  # noqa: S608
        {"m": message_id},
    ).one_or_none()
    if row is None:
        raise NotAvailable()
    message = _message_view(row)
    if row.question_id is not None and row.question_id not in BY_ID:
        return {"message": message, "reply": _reply("not_connected", NOT_OPEN)}
    if row.project_id is not None:
        try:
            require_visible(db, actor, row.project_id)
        except NotAvailable:
            return {"message": message, "reply": _reply("not_open", NOT_OPEN)}
    reply = _resolve(
        db, actor, asked=row.asked, question_id=row.question_id, project_id=row.project_id
    )
    return {"message": message, "reply": reply}


def forget(db: Session, conversation_id: uuid.UUID) -> None:
    """Remove one of the person's own conversations, with its questions."""
    _conversation(db, conversation_id)
    db.execute(text("DELETE FROM assistant_conversations WHERE id = :c"), {"c": conversation_id})
