"""Files kept with a service GRN or a site purchase (stored by the documents module)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.modules.receiving.service import MODULE, InvalidReceipt
from app.platform.documents.public import InvalidDocument, store

MAX_FILES = 5
PURPOSE = {"measurement": "measurement", "challan": "challan", "invoice": "vendor_invoice"}


def attach(
    db: Session,
    actor: Principal,
    kind: str,
    subject_id: uuid.UUID,
    role: str,
    filename: str,
    data: bytes,
) -> None:
    try:
        doc = store(
            db,
            org_id=actor.org_id,
            owner_module=MODULE,
            purpose=PURPOSE[role],
            filename=filename,
            data=data,
            subject=(f"receiving_{kind}", str(subject_id)),
            uploaded_by=actor.user_id,
        )
    except InvalidDocument as exc:
        raise InvalidReceipt(str(exc)) from exc
    db.execute(
        text(
            "INSERT INTO receiving_attachments (id, org_id, subject_kind, subject_id, role,"
            " document_id, filename) VALUES (:id, :o, :k, :s, :r, :d, :f)"
        ),
        {
            "id": uuid.uuid4(),
            "o": actor.org_id,
            "k": kind,
            "s": subject_id,
            "r": role,
            "d": doc.id,
            "f": (filename or role)[:200],
        },
    )


def attachments(db: Session, kind: str, subject_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT role, document_id, filename FROM receiving_attachments"
            " WHERE subject_kind = :k AND subject_id = :s ORDER BY role, filename"
        ),
        {"k": kind, "s": subject_id},
    ).all()
    return [
        {"role": r.role, "document_id": str(r.document_id), "filename": r.filename} for r in rows
    ]
