"""Tender & Project Plan (screen 5): the tender pack, and the review of its conditions.

**The documents.** A project's tender pack is registered here: which stored files belong to
the project, what kind of document each one is, and whether a person has read it. The file
itself lives in `documents`.

**The conditions.** Each condition is one row carrying the tender's own wording, what it means
for buying (`risk`, `comment`, `action`), where that came from, and what a person did with it.
`extract` asks the AI gateway to read the registered tender files and records whatever it
returns as **pending suggestions** - never as decided conditions, because AI never decides
(hard rule 1) and an extraction is a suggestion awaiting review (hard rule 4). With no provider
configured nothing comes back, `extract` says so in words a screen can show, and the conditions
are typed in by hand. That is the required behaviour, not a failure.

The screen's bar charts are read from the `schedule`, `planner` and budget endpoints.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.principal import Principal
from app.platform.ai_gateway import public as ai
from app.platform.audit.public import record
from app.platform.documents.public import download_link
from app.platform.documents.public import get as document_meta
from app.platform.identity.public import tenant_users

MODULE = "capex"
AI_CAPABILITY = "tender.extract_conditions.v1"
# What each kind of document is called in its file's name; the first that fits is taken.
_NAMES = (
    ("addendum", r"addend|corrigend"),
    ("vendor_list", r"vendor|makes?\b|\bavl\b"),
    ("boq", r"\bboq\b|quantit"),
    ("drawings", r"drawing|layout|\bgad?\b|\.zip$"),
    ("technical", r"technical|specification|\bspecs?\b|data ?sheet"),
    ("approval", r"approval"),
    ("notice", r"\bnit\b|notice|instructions? to|\bitb\b"),
    ("commercial", r"condition|commercial|\bgcc\b|\bscc\b|contract"),
    ("tender", r"tender"),
)
PURPOSES = (*(name for name, _ in _NAMES), "other")
# The documents that state conditions, and the files that words can be read from.
STATES_CONDITIONS = ("commercial", "tender", "addendum", "notice", "approval")
READABLE = (".pdf", ".docx")
RISKS = ("high", "medium", "low")
DECISIONS = ("accepted", "corrected", "rejected")
MAX_CONDITIONS = 100
MAX_READ = 10  # files in one reading, as the AI gateway allows

RECEIVED = "received"
REVIEWED = "reviewed"
PENDING = "pending"
SETTLED = ("accepted", "corrected")  # what a person has agreed to

_DOC_COLUMNS = (
    "id, project_id, document_id, purpose, status, reviewed_by, reviewed_at, added_by, added_at"
)
_CONDITION_COLUMNS = (
    "id, project_id, position, kind, quoted_text, source, ai_request_id, ai_text, risk,"
    " note, decision, decided_by, decided_at, created_at, updated_at, comment, action, simulated"
)


# -- the tender pack --------------------------------------------------------------------------


def _document_view(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "document_id": str(row.document_id),
        "purpose": row.purpose,
        "status": row.status,
        "reviewed_by": str(row.reviewed_by) if row.reviewed_by else None,
        "reviewed_at": row.reviewed_at.isoformat() if row.reviewed_at else None,
        "added_by": str(row.added_by) if row.added_by else None,
        "added_at": row.added_at.isoformat(),
    }


def _with_filename(db: Session, view: dict[str, Any]) -> dict[str, Any]:
    """The register keeps no file name; the documents module owns it.

    A file that has since been deleted leaves its register row in place, saying so, rather
    than disappearing from a review that already happened.
    """
    try:
        meta = document_meta(db, uuid.UUID(view["document_id"]), owner_module=MODULE)
    except NotAvailable:
        return {**view, "filename": None, "size_bytes": None, "available": False}
    return {
        **view,
        "filename": meta.safe_filename,
        "size_bytes": meta.size_bytes,
        "available": True,
    }


def register(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    purpose: str,
) -> dict[str, Any]:
    """Add a stored file to the project's tender pack."""
    if purpose not in PURPOSES:
        raise Conflict(f"a tender document's purpose must be one of {list(PURPOSES)}")
    document_meta(db, document_id, owner_module=MODULE)
    existing = db.execute(
        text(f"SELECT {_DOC_COLUMNS} FROM capex_tender_documents WHERE document_id = :d"),  # noqa: S608
        {"d": document_id},
    ).one_or_none()
    if existing is not None:
        raise Conflict("that file is already in a project's tender pack")
    row_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO capex_tender_documents"
            " (id, org_id, project_id, document_id, purpose, added_by)"
            " VALUES (:id, :o, :p, :d, :purpose, :by)"
        ),
        {
            "id": row_id,
            "o": actor.org_id,
            "p": project_id,
            "d": document_id,
            "purpose": purpose,
            "by": actor.user_id,
        },
    )
    record(
        db,
        org_id=actor.org_id,
        action="capex.tender_document_added",
        subject_type="project",
        subject_id=str(project_id),
        actor_user_id=actor.user_id,
        data={"document_id": str(document_id), "purpose": purpose},
    )
    return _with_filename(db, _document_view(_document_row(db, row_id)))


def _document_row(db: Session, row_id: uuid.UUID) -> Any:
    row = db.execute(
        text(f"SELECT {_DOC_COLUMNS} FROM capex_tender_documents WHERE id = :id"),  # noqa: S608
        {"id": row_id},
    ).one_or_none()
    if row is None:
        raise NotAvailable()
    return row


def documents(db: Session, project_id: uuid.UUID) -> list[dict[str, Any]]:
    sql = (
        "SELECT "  # noqa: S608 - a fixed column list
        f"{_DOC_COLUMNS}"
        " FROM capex_tender_documents WHERE project_id = :p ORDER BY added_at"
    )
    rows = db.execute(text(sql), {"p": project_id}).all()
    names = _names(db)
    return [
        _with_filename(db, _document_view(r)) | {"reviewed_by_name": names.get(r.reviewed_by)}
        for r in rows
    ]


def _names(db: Session) -> dict[uuid.UUID, str]:
    return {uuid.UUID(str(u["user_id"])): str(u["full_name"]) for u in tenant_users(db)}


def link(db: Session, actor: Principal, project_id: uuid.UUID, document_id: uuid.UUID) -> str:
    """A short-lived link to a file of this project's tender."""
    if not db.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM capex_tender_documents"
            " WHERE project_id = :p AND document_id = :d)"
        ),
        {"p": project_id, "d": document_id},
    ):
        raise NotAvailable()
    return download_link(db, document_id, owner_module=MODULE, principal=actor)


def purpose_of(filename: str) -> str:
    """What kind of tender document a file is, by its name."""
    name = filename.lower().replace("_", " ").replace("-", " ")
    return next((kind for kind, words in _NAMES if re.search(words, name)), "other")


def set_purpose(
    db: Session, actor: Principal, project_id: uuid.UUID, document_id: uuid.UUID, purpose: str
) -> dict[str, Any]:
    """A person says what kind of document it is, where its name did not."""
    row_id = db.scalar(
        text(
            "UPDATE capex_tender_documents SET purpose = :k"
            " WHERE project_id = :p AND document_id = :d RETURNING id"
        ),
        {"k": purpose, "p": project_id, "d": document_id},
    )
    if row_id is None:
        raise NotAvailable()
    record(
        db,
        org_id=actor.org_id,
        action="capex.tender_document_kind_changed",
        subject_type="project",
        subject_id=str(project_id),
        actor_user_id=actor.user_id,
        data={"document_id": str(document_id), "purpose": purpose},
    )
    return _with_filename(db, _document_view(_document_row(db, row_id)))


def mark_reviewed(
    db: Session, actor: Principal, project_id: uuid.UUID, document_id: uuid.UUID
) -> dict[str, Any]:
    """A person says they have read this file. Only a person can say that."""
    row = db.execute(
        text(
            f"SELECT {_DOC_COLUMNS} FROM capex_tender_documents"  # noqa: S608
            " WHERE project_id = :p AND document_id = :d"
        ),
        {"p": project_id, "d": document_id},
    ).one_or_none()
    if row is None:
        raise NotAvailable()
    if row.status == REVIEWED:
        raise Conflict("that file has already been marked as read")
    db.execute(
        text(
            "UPDATE capex_tender_documents SET status = :s, reviewed_by = :by,"
            " reviewed_at = now() WHERE id = :id"
        ),
        {"s": REVIEWED, "by": actor.user_id, "id": row.id},
    )
    record(
        db,
        org_id=actor.org_id,
        action="capex.tender_document_reviewed",
        subject_type="project",
        subject_id=str(project_id),
        actor_user_id=actor.user_id,
        data={"document_id": str(document_id)},
    )
    return _with_filename(db, _document_view(_document_row(db, row.id)))


# -- the conditions ---------------------------------------------------------------------------


def _condition_view(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "position": row.position,
        "kind": row.kind,
        "quoted_text": row.quoted_text,
        "source": row.source,
        "method": ai.METHOD if row.source == "ai" else "manual",
        "ai_request_id": str(row.ai_request_id) if row.ai_request_id else None,
        "ai_text": row.ai_text,
        "corrected": row.ai_text is not None and row.ai_text != row.quoted_text,
        "risk": row.risk,
        "comment": row.comment,
        "action": row.action,
        "simulated": row.simulated,
        "note": row.note,
        "decision": row.decision,
        "decided_by": str(row.decided_by) if row.decided_by else None,
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }


def _condition_row(db: Session, project_id: uuid.UUID, condition_id: uuid.UUID) -> Any:
    row = db.execute(
        text(
            f"SELECT {_CONDITION_COLUMNS} FROM capex_tender_conditions"  # noqa: S608
            " WHERE id = :id AND project_id = :p"
        ),
        {"id": condition_id, "p": project_id},
    ).one_or_none()
    if row is None:
        raise NotAvailable()
    return row


def conditions(db: Session, project_id: uuid.UUID) -> list[dict[str, Any]]:
    sql = (
        "SELECT "  # noqa: S608 - a fixed column list
        f"{_CONDITION_COLUMNS}"
        " FROM capex_tender_conditions WHERE project_id = :p ORDER BY position, created_at"
    )
    rows = db.execute(text(sql), {"p": project_id}).all()
    names = _names(db)
    return [_condition_view(r) | {"decided_by_name": names.get(r.decided_by)} for r in rows]


def _next_position(db: Session, project_id: uuid.UUID) -> int:
    count = db.execute(
        text("SELECT count(*) FROM capex_tender_conditions WHERE project_id = :p"),
        {"p": project_id},
    ).scalar_one()
    if int(count) >= MAX_CONDITIONS:
        raise Conflict(f"a project takes at most {MAX_CONDITIONS} tender conditions")
    position = db.execute(
        text(
            "SELECT coalesce(max(position), 0) FROM capex_tender_conditions WHERE project_id = :p"
        ),
        {"p": project_id},
    ).scalar_one()
    return int(position) + 1


def _normal_kind(kind: str) -> str:
    cleaned = kind.strip().lower().replace(" ", "_").replace("-", "_")
    if not 3 <= len(cleaned) <= 40 or not all(c.isalpha() or c == "_" for c in cleaned):
        raise Conflict(
            "a condition's kind is 3 to 40 letters and underscores, like 'payment_terms'"
        )
    return cleaned


def add_condition(
    db: Session, actor: Principal, project_id: uuid.UUID, fields: dict[str, Any]
) -> dict[str, Any]:
    """A condition typed in by a person: the ordinary path while no provider is configured.

    A hand-entered clause is not a suggestion waiting for review - the person entering it
    is the reviewer - so it is recorded as `accepted` by them, with no AI request behind it.
    """
    kind = _normal_kind(str(fields.get("kind") or ""))
    quoted_text = str(fields.get("quoted_text") or "").strip()
    if not quoted_text:
        raise Conflict("a condition needs the tender's wording")
    risk = fields.get("risk")
    if risk is not None and risk not in RISKS:
        raise Conflict(f"risk must be one of {list(RISKS)}")
    condition_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO capex_tender_conditions (id, org_id, project_id, position, kind,"
            " quoted_text, source, risk, note, comment, action, decision, decided_by, decided_at,"
            " created_by) VALUES (:id, :o, :p, :pos, :kind, :text, 'manual', :risk, :note,"
            " :comment, :action, 'accepted', :by, now(), :by)"
        ),
        {
            "id": condition_id,
            "o": actor.org_id,
            "p": project_id,
            "pos": _next_position(db, project_id),
            "kind": kind,
            "text": quoted_text,
            "risk": risk,
            "note": str(fields.get("note") or ""),
            "comment": str(fields.get("comment") or "").strip(),
            "action": str(fields.get("action") or "").strip(),
            "by": actor.user_id,
        },
    )
    record(
        db,
        org_id=actor.org_id,
        action="capex.tender_condition_added",
        subject_type="project",
        subject_id=str(project_id),
        actor_user_id=actor.user_id,
        data={"condition_id": str(condition_id), "kind": kind, "source": "manual"},
    )
    return _condition_view(_condition_row(db, project_id, condition_id))


def decide(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID,
    condition_id: uuid.UUID,
    fields: dict[str, Any],
) -> dict[str, Any]:
    """Record what a person decided about one condition.

    A reviewer may rate the risk, write a note, correct the wording and settle the clause.
    Correcting an AI-suggested wording keeps the model's own text in `ai_text`: the
    gateway holds what was suggested, this row holds what was decided, and neither
    overwrites the other.
    """
    row = _condition_row(db, project_id, condition_id)
    changes: dict[str, Any] = {}
    if "risk" in fields and fields["risk"] is not None:
        if fields["risk"] not in RISKS:
            raise Conflict(f"risk must be one of {list(RISKS)}")
        changes["risk"] = fields["risk"]
    for own in ("note", "comment", "action"):
        if fields.get(own) is not None:
            changes[own] = str(fields[own])
    if "quoted_text" in fields and fields["quoted_text"] is not None:
        corrected = str(fields["quoted_text"]).strip()
        if not corrected:
            raise Conflict("a condition needs the tender's wording")
        changes["quoted_text"] = corrected
    decision = fields.get("decision")
    if decision is not None:
        if decision not in DECISIONS:
            raise Conflict(f"a decision must be one of {list(DECISIONS)}")
        if decision == "corrected" and "quoted_text" not in changes:
            raise Conflict("a corrected condition needs the wording it was corrected to")
        changes["decision"] = decision
    if not changes:
        return _condition_view(row)

    sets = ", ".join(f"{k} = :{k}" for k in changes)
    extra = ", decided_by = :by, decided_at = now()" if "decision" in changes else ""
    sql = (
        "UPDATE capex_tender_conditions SET "  # noqa: S608 - keys are checked above
        f"{sets}{extra}"
        ", updated_at = now() WHERE id = :id"
    )
    db.execute(text(sql), {**changes, "by": actor.user_id, "id": condition_id})
    record(
        db,
        org_id=actor.org_id,
        action="capex.tender_condition_noted"
        if set(changes) == {"note"}
        else "capex.tender_condition_decided",
        subject_type="project",
        subject_id=str(project_id),
        actor_user_id=actor.user_id,
        data={
            "condition_id": str(condition_id),
            "kind": row.kind,
            "changed": sorted(changes),
            "decision": changes.get("decision", row.decision),
        },
    )
    return _condition_view(_condition_row(db, project_id, condition_id))


def remove_condition(
    db: Session, actor: Principal, project_id: uuid.UUID, condition_id: uuid.UUID
) -> None:
    """Delete a condition somebody typed by mistake.

    An AI suggestion is not deleted: it is rejected, so the record still shows that a model
    said it and a person threw it out.
    """
    row = _condition_row(db, project_id, condition_id)
    if row.source == "ai":
        raise Conflict("reject an AI suggestion rather than deleting it, so the record keeps it")
    db.execute(text("DELETE FROM capex_tender_conditions WHERE id = :id"), {"id": condition_id})
    record(
        db,
        org_id=actor.org_id,
        action="capex.tender_condition_removed",
        subject_type="project",
        subject_id=str(project_id),
        actor_user_id=actor.user_id,
        data={"condition_id": str(condition_id), "kind": row.kind},
    )


# -- asking the gateway to read the pack ------------------------------------------------------


def extract(db: Session, actor: Principal, project_id: uuid.UUID) -> dict[str, Any]:
    """Ask the AI gateway to read the project's tender files, and record what comes back.

    Everything it returns becomes a **pending** condition for a person to decide. Nothing
    is accepted here, and no figure is parsed out of the wording: the clause is stored as
    the document spelled it.
    """
    pack = [
        d
        for d in documents(db, project_id)
        if d["purpose"] in STATES_CONDITIONS
        and d["available"]
        and d["filename"].lower().endswith(READABLE)
    ]
    if not pack:
        raise Conflict("add the tender document to the project before asking for a reading")
    pack.sort(key=lambda d: STATES_CONDITIONS.index(d["purpose"]))
    left_out = pack[MAX_READ:]
    pack = pack[:MAX_READ]
    waiting = db.execute(
        text(
            "SELECT count(*) FROM capex_tender_conditions"
            " WHERE project_id = :p AND source = 'ai' AND decision = 'pending'"
        ),
        {"p": project_id},
    ).scalar_one()
    if int(waiting):
        raise Conflict(
            f"{waiting} suggestion(s) from an earlier reading are still waiting for a"
            " decision; decide or reject those first"
        )

    ref = ai.submit(
        db,
        capability=AI_CAPABILITY,
        org_id=actor.org_id,
        requested_by=actor.user_id,
        inputs={"project_id": str(project_id)},
        document_ids=[uuid.UUID(d["document_id"]) for d in pack],
    )
    result = ai.run(db, ref.id)
    suggested: list[dict[str, Any]] = []
    output = result.output if result else None
    for condition in (output or {}).get("conditions", ()):
        suggested.append(_suggest(db, actor, project_id, ref.id, condition, ref.simulated))
    note = result.note if result else ""
    if left_out:
        note += f" {len(left_out)} more documents were not read: {MAX_READ} is the most at once."
    return {
        "request_id": str(ref.id),
        "capability": ref.capability,
        "status": result.status if result else ref.status,
        "provider": ref.provider,
        "model": ref.model,
        "simulated": ref.simulated,
        "method": ai.METHOD,
        "documents_read": len(pack),
        "note": note.strip(),
        "conditions": suggested,
        "manual_entry_needed": not suggested,
    }


def _suggest(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID,
    request_id: uuid.UUID,
    condition: dict[str, Any],
    simulated: bool,
) -> dict[str, Any]:
    kind = _normal_kind(str(condition.get("kind") or ""))
    quoted_text = str(condition.get("quoted_text") or "").strip()
    if not quoted_text:
        raise Conflict("the gateway returned a condition with no wording")
    condition_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO capex_tender_conditions (id, org_id, project_id, position, kind,"
            " quoted_text, source, ai_request_id, ai_text, risk, comment, action, simulated,"
            " created_by) VALUES (:id, :o, :p, :pos, :kind, :text, 'ai', :req, :text, :risk,"
            " :comment, :action, :simulated, :by)"
        ),
        {
            "id": condition_id,
            "o": actor.org_id,
            "p": project_id,
            "pos": _next_position(db, project_id),
            "kind": kind,
            "text": quoted_text,
            "req": request_id,
            "risk": condition.get("risk"),
            "comment": str(condition.get("comment") or "").strip(),
            "action": str(condition.get("action") or "").strip(),
            "simulated": simulated,
            "by": actor.user_id,
        },
    )
    record(
        db,
        org_id=actor.org_id,
        action="capex.tender_condition_suggested",
        subject_type="project",
        subject_id=str(project_id),
        actor_user_id=actor.user_id,
        data={"condition_id": str(condition_id), "kind": kind, "ai_request_id": str(request_id)},
    )
    return _condition_view(_condition_row(db, project_id, condition_id))


# -- the screen's header ----------------------------------------------------------------------


def overview(db: Session, project_id: uuid.UUID) -> dict[str, Any]:
    """What the screen needs before it draws anything: the counts, the labels the AI tab
    must carry, and what this screen cannot show."""
    pack = documents(db, project_id)
    rows = conditions(db, project_id)
    entry = next((c for c in ai.catalogue() if c["id"] == AI_CAPABILITY), None)
    return {
        "project_id": str(project_id),
        "documents": {
            "total": len(pack),
            "reviewed": sum(1 for d in pack if d["status"] == REVIEWED),
            "tender": sum(1 for d in pack if d["purpose"] == "tender"),
        },
        "conditions": {
            "total": len(rows),
            "high_risk": sum(1 for c in rows if c["risk"] == "high" and c["decision"] in SETTLED),
            "pending": sum(1 for c in rows if c["decision"] == PENDING),
            "from_ai": sum(1 for c in rows if c["source"] == "ai"),
            "rated": sum(1 for c in rows if c["risk"] is not None),
        },
        "extraction": {
            "capability": AI_CAPABILITY,
            "available": entry is not None and entry["provider"] != "none",
            "provider": entry["provider"] if entry else None,
            "model": entry["model"] if entry else None,
            "simulated": entry["simulated"] if entry else None,
            "method": ai.METHOD,
            "note": (
                ""
                if entry is not None and entry["provider"] != "none"
                else "No AI provider is configured, so the conditions are entered by hand."
            ),
        },
        "not_available": [],
    }


def risk_counts(db: Session) -> dict[str, dict[str, int]]:
    """Per project: how many tender conditions a person has rated high, medium or low, how
    many nobody has rated, and how many AI suggestions are still waiting for a decision.

    This is what a roll-up screen may say about tender risk, and it is a count of **human
    judgements**, not a score: `unrated` is a real state, and a project with nothing rated
    is not a project with no risk.
    """
    rows = db.execute(
        text(
            "SELECT project_id,"
            " count(*) FILTER (WHERE risk = 'high' AND decision IN ('accepted', 'corrected'))"
            "   AS high,"
            " count(*) FILTER (WHERE risk = 'medium' AND decision IN ('accepted', 'corrected'))"
            "   AS medium,"
            " count(*) FILTER (WHERE risk = 'low' AND decision IN ('accepted', 'corrected'))"
            "   AS low,"
            " count(*) FILTER (WHERE risk IS NULL) AS unrated,"
            " count(*) FILTER (WHERE decision = 'pending') AS pending,"
            " count(*) AS total"
            " FROM capex_tender_conditions GROUP BY project_id"
        )
    ).all()
    return {
        str(r.project_id): {
            "high": int(r.high),
            "medium": int(r.medium),
            "low": int(r.low),
            "unrated": int(r.unrated),
            "pending": int(r.pending),
            "total": int(r.total),
        }
        for r in rows
    }
