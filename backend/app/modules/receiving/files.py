"""Files kept with a service GRN or a site purchase (stored by the documents module)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import NotAvailable
from app.core.principal import Principal
from app.modules.receiving.service import MODULE, InvalidReceipt
from app.platform.documents.public import InvalidDocument, download_link, store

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


def link(
    db: Session, actor: Principal, kind: str, subject_id: uuid.UUID, document_id: uuid.UUID
) -> dict[str, str]:
    """A short-lived link (five minutes, this person only) to one file kept with a receipt.
    The caller has already checked that the person may see the receipt; here the file must
    really be one of that receipt's."""
    row = db.execute(
        text(
            "SELECT filename FROM receiving_attachments"
            " WHERE subject_kind = :k AND subject_id = :s AND document_id = :d"
        ),
        {"k": kind, "s": subject_id, "d": document_id},
    ).first()
    if row is None:
        raise NotAvailable()
    url = download_link(db, document_id, owner_module=MODULE, principal=actor)
    return {"url": url, "filename": row.filename}


def challan_link(db: Session, actor: Principal, document_id: uuid.UUID | None) -> dict[str, str]:
    """The same for the one file of a delivery challan (already checked by the caller)."""
    if document_id is None:
        raise NotAvailable()
    return {
        "url": download_link(db, document_id, owner_module=MODULE, principal=actor),
        "filename": "challan",
    }
