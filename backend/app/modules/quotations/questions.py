"""A question to a vendor about its quote, and its answer. The quote is never changed by it."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, Forbidden
from app.core.events import publish
from app.core.principal import Principal
from app.platform.audit.public import record


def ask(
    db: Session, actor: Principal, rfq: dict[str, Any], quotation_id: uuid.UUID, question: str
) -> dict[str, Any]:
    """Whoever may award may ask, while the RFQ is not settled."""
    from app.modules.quotations import service

    if service.AWARD not in actor.permissions:
        raise Forbidden()
    rfq_id = uuid.UUID(str(rfq["id"]))
    vendor = db.scalar(
        text(
            "SELECT vendor_org_id FROM quotations"
            " WHERE id = :q AND rfq_id = :r AND status = 'submitted'"
        ),
        {"q": quotation_id, "r": rfq_id},
    )
    if vendor is None:
        raise service.NotFound()
    if service.award_statuses(db, [rfq_id]):
        raise Conflict("this RFQ has been awarded")
    question_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO quotation_questions (id, org_id, quotation_id, rfq_id, vendor_org_id,"
            " question, asked_by) VALUES (:id, :o, :q, :r, :v, :text, :by)"
        ),
        {
            "id": question_id,
            "o": actor.org_id,
            "q": quotation_id,
            "r": rfq_id,
            "v": vendor,
            "text": question.strip(),
            "by": actor.user_id,
        },
    )
    record(
        db,
        org_id=actor.org_id,
        action="quotations.question_asked",
        actor_user_id=actor.user_id,
        subject_type=service.SUBJECT,
        subject_id=str(rfq_id),
        data={"ref": rfq["number"], "note": f"Asked a vendor: {question.strip()[:200]}"},
    )
    publish(
        db,
        module=service.MODULE,
        org_id=actor.org_id,
        event_type="quotations.question_asked",
        version=1,
        payload={
            "question_id": str(question_id),
            "rfq_id": str(rfq_id),
            "vendor_org_id": str(vendor),
        },
    )
    return next(q for q in asked(db, rfq_id) if q["id"] == question_id)


def asked(db: Session, rfq_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT id, quotation_id, vendor_org_id, question, asked_by, asked_at, answer,"
            " answered_at FROM quotation_questions WHERE rfq_id = :r ORDER BY asked_at"
        ),
        {"r": rfq_id},
    )
    return [dict(r) for r in rows.mappings()]


def for_vendor(db: Session) -> list[dict[str, Any]]:
    """Vendor context: what companies asked about this vendor's quotes."""
    return [
        dict(r)
        for r in db.execute(text("SELECT * FROM quotation_questions_for_vendor()")).mappings()
    ]


def answer(db: Session, question_id: uuid.UUID, said: str) -> dict[str, Any]:
    """Vendor context. An answer is given once; it is part of the record of the award."""
    from app.modules.quotations.service import NotFound

    mine = {q["id"]: q for q in for_vendor(db)}
    if question_id not in mine:
        raise NotFound()
    if not db.scalar(
        text("SELECT quotation_answer(:q, :a)"), {"q": question_id, "a": said.strip()}
    ):
        raise Conflict("this question has already been answered")
    return next(q for q in for_vendor(db) if q["id"] == question_id)
