"""Vendor compliance documents: upload, GoXL review, controlled viewing (ADR-0004, D14).

- The vendor uploads GST certificate, PAN card, cancelled cheques (one per bank account),
  certificates (with name and optional expiry) and other files. A new GST certificate,
  PAN or cheque for the same account supersedes the previous one.
- GoXL (`vendors.verify`) accepts or rejects (reason) each pending document.
- A buyer with a relationship past the invitation stage sees the vendor's *accepted*
  documents, never cheques (bank details stay finance-only).
- Every file view goes through a short-lived, user-bound link (documents module), issued
  only after this module's own check, and is audited.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.principal import Principal
from app.platform.audit.public import record
from app.platform.documents.public import download_link, store

MODULE = "vendors"
DOC_TYPES = ("gst_certificate", "pan_card", "cancelled_cheque", "certificate", "other")
SINGLE = ("gst_certificate", "pan_card")  # one current document of each
REQUIRED_FOR_APPROVAL = ("gst_certificate", "pan_card")  # D14

COLUMNS = (
    "id, doc_type, bank_account_id, title, valid_until, filename, file_type, size_bytes,"
    " status, review_reason, reviewed_at, created_at"
)


class InvalidDocumentRequest(ValueError):
    pass


@dataclass(frozen=True)
class Upload:
    doc_type: str
    filename: str
    data: bytes
    title: str | None = None
    valid_until: date | None = None
    bank_account_id: uuid.UUID | None = None


def _row(r: Any) -> dict[str, Any]:
    out = dict(r)
    vu = out.get("valid_until")
    out["expired"] = bool(vu and vu < date.today())
    return out


# -- vendor -------------------------------------------------------------------------------


def own_documents(
    db: Session, principal: Principal, *, include_old: bool = False
) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            f"SELECT {COLUMNS} FROM vendor_documents WHERE org_id = :o"  # noqa: S608
            " AND (:old OR status NOT IN ('superseded', 'withdrawn')) ORDER BY created_at"
        ),
        {"o": principal.org_id, "old": include_old},
    ).mappings()
    return [_row(r) for r in rows]


def upload(db: Session, principal: Principal, up: Upload) -> dict[str, Any]:
    if up.doc_type not in DOC_TYPES:
        raise InvalidDocumentRequest(f"document type must be one of {', '.join(DOC_TYPES)}")
    if (up.doc_type == "cancelled_cheque") != (up.bank_account_id is not None):
        raise InvalidDocumentRequest("a cancelled cheque must name its bank account, and only it")
    if up.doc_type == "certificate" and not (up.title and up.title.strip()):
        raise InvalidDocumentRequest("give the certificate's name (for example ISO 9001)")
    vendor = principal.org_id
    if up.bank_account_id is not None:
        status = db.scalar(
            text("SELECT status FROM vendor_bank_accounts WHERE id = :b AND org_id = :o"),
            {"b": up.bank_account_id, "o": vendor},
        )
        if status is None:
            raise NotAvailable()
        if status == "inactive":
            raise Conflict("this bank account is inactive")
    meta = store(
        db,
        org_id=vendor,
        owner_module=MODULE,
        purpose=up.doc_type,
        filename=up.filename,
        data=up.data,
        subject=("vendor", str(vendor)),
        uploaded_by=principal.user_id,
    )
    if up.doc_type in SINGLE or up.bank_account_id is not None:
        db.execute(
            text(
                "UPDATE vendor_documents SET status = 'superseded', updated_at = now()"
                " WHERE org_id = :o AND doc_type = :t"
                " AND bank_account_id IS NOT DISTINCT FROM :b"
                " AND status IN ('pending_review', 'accepted', 'rejected')"
            ),
            {"o": vendor, "t": up.doc_type, "b": up.bank_account_id},
        )
    doc_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO vendor_documents (id, org_id, doc_type, document_id, bank_account_id,"
            " title, valid_until, filename, file_type, size_bytes, uploaded_by)"
            " VALUES (:id, :o, :t, :d, :b, :title, :vu, :fn, :ft, :size, :u)"
        ),
        {
            "id": doc_id,
            "o": vendor,
            "t": up.doc_type,
            "d": meta.id,
            "b": up.bank_account_id,
            "title": up.title.strip() if up.title else None,
            "vu": up.valid_until,
            "fn": meta.safe_filename,
            "ft": meta.file_type,
            "size": meta.size_bytes,
            "u": principal.user_id,
        },
    )
    record(
        db,
        org_id=vendor,
        action="vendors.document_uploaded",
        actor_user_id=principal.user_id,
        actor_org_id=vendor,
        subject_type="vendor_document",
        subject_id=str(doc_id),
        data={"doc_type": up.doc_type, "duplicate": meta.duplicate_of is not None},
    )
    out = next(d for d in own_documents(db, principal) if d["id"] == doc_id)
    out["duplicate_of_earlier_upload"] = meta.duplicate_of is not None
    return out


def withdraw(db: Session, principal: Principal, vendor_document_id: uuid.UUID) -> None:
    status = db.scalar(
        text("SELECT status FROM vendor_documents WHERE id = :id AND org_id = :o FOR UPDATE"),
        {"id": vendor_document_id, "o": principal.org_id},
    )
    if status is None:
        raise NotAvailable()
    if status not in ("pending_review", "rejected"):
        raise Conflict(f"a {status} document cannot be withdrawn")
    db.execute(
        text("UPDATE vendor_documents SET status = 'withdrawn', updated_at = now() WHERE id = :id"),
        {"id": vendor_document_id},
    )
    record(
        db,
        org_id=principal.org_id,
        action="vendors.document_withdrawn",
        actor_user_id=principal.user_id,
        actor_org_id=principal.org_id,
        subject_type="vendor_document",
        subject_id=str(vendor_document_id),
    )


def _link(db: Session, principal: Principal, row: Any) -> dict[str, str]:
    url = download_link(
        db,
        row.document_id,
        owner_module=MODULE,
        principal=principal,
        document_org_id=row.org_id,
    )
    return {"url": url, "filename": row.filename, "expires_in_seconds": "300"}


def own_link(db: Session, principal: Principal, vendor_document_id: uuid.UUID) -> dict[str, str]:
    row = db.execute(
        text(
            "SELECT org_id, document_id, filename FROM vendor_documents"
            " WHERE id = :id AND org_id = :o"
        ),
        {"id": vendor_document_id, "o": principal.org_id},
    ).first()
    if row is None:
        raise NotAvailable()
    return _link(db, principal, row)


# -- platform ---------------------------------------------------------------------------------


def platform_documents(db: Session, vendor_org_id: uuid.UUID) -> list[dict[str, Any]]:
    if not db.scalar(
        text("SELECT EXISTS (SELECT 1 FROM vendor_profiles WHERE org_id = :o)"),
        {"o": vendor_org_id},
    ):
        raise NotAvailable()
    rows = db.execute(
        text(f"SELECT {COLUMNS} FROM vendor_documents WHERE org_id = :o ORDER BY created_at"),  # noqa: S608
        {"o": vendor_org_id},
    ).mappings()
    return [_row(r) for r in rows]


def platform_link(
    db: Session, actor: Principal, vendor_org_id: uuid.UUID, vendor_document_id: uuid.UUID
) -> dict[str, str]:
    row = db.execute(
        text(
            "SELECT org_id, document_id, filename FROM vendor_documents"
            " WHERE id = :id AND org_id = :o"
        ),
        {"id": vendor_document_id, "o": vendor_org_id},
    ).first()
    if row is None:
        raise NotAvailable()
    return _link(db, actor, row)


def review(
    db: Session,
    actor: Principal,
    vendor_org_id: uuid.UUID,
    vendor_document_id: uuid.UUID,
    *,
    action: str,
    reason: str | None,
) -> str:
    to = {"accept": "accepted", "reject": "rejected"}[action]
    if to == "rejected" and not (reason and reason.strip()):
        raise Conflict("a reason is required")
    row = db.execute(
        text(
            "SELECT status, doc_type FROM vendor_documents WHERE id = :id AND org_id = :o"
            " FOR UPDATE"
        ),
        {"id": vendor_document_id, "o": vendor_org_id},
    ).first()
    if row is None:
        raise NotAvailable()
    if row.status != "pending_review":
        raise Conflict(f"cannot {action} a document that is {row.status}")
    db.execute(
        text(
            "UPDATE vendor_documents SET status = :s, review_reason = :r, reviewed_by = :u,"
            " reviewed_at = now(), updated_at = now() WHERE id = :id"
        ),
        {"s": to, "r": reason, "u": actor.user_id, "id": vendor_document_id},
    )
    record(
        db,
        org_id=vendor_org_id,
        action=f"vendors.document_{to}",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="vendor_document",
        subject_id=str(vendor_document_id),
        data={"doc_type": row.doc_type, "reason": reason},
    )
    return to


def missing_for_approval(db: Session, vendor_org_id: uuid.UUID) -> list[str]:
    """Required documents (D14) without an accepted, current copy."""
    have = set(
        db.scalars(
            text(
                "SELECT doc_type FROM vendor_documents WHERE org_id = :o AND status = 'accepted'"
                " AND (valid_until IS NULL OR valid_until >= current_date)"
            ),
            {"o": vendor_org_id},
        )
    )
    return [t for t in REQUIRED_FOR_APPROVAL if t not in have]


def has_accepted_cheque(db: Session, vendor_org_id: uuid.UUID, bank_account_id: uuid.UUID) -> bool:
    return bool(
        db.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM vendor_documents WHERE org_id = :o"
                " AND bank_account_id = :b AND doc_type = 'cancelled_cheque'"
                " AND status = 'accepted')"
            ),
            {"o": vendor_org_id, "b": bank_account_id},
        )
    )


# -- buyer ------------------------------------------------------------------------------------


def _relationship_vendor(db: Session, relationship_id: uuid.UUID) -> uuid.UUID:
    vendor = db.scalar(
        text("SELECT vendor_org_id FROM buyer_vendor_relationships WHERE id = :id"),
        {"id": relationship_id},
    )
    if vendor is None:
        raise NotAvailable()
    return uuid.UUID(str(vendor))


def buyer_documents(db: Session, relationship_id: uuid.UUID) -> list[dict[str, Any]]:
    """Accepted, non-cheque documents; RLS returns nothing before the vendor has accepted
    the invitation."""
    vendor = _relationship_vendor(db, relationship_id)
    rows = db.execute(
        text(f"SELECT {COLUMNS} FROM vendor_documents WHERE org_id = :o ORDER BY created_at"),  # noqa: S608
        {"o": vendor},
    ).mappings()
    return [_row(r) for r in rows]


def buyer_link(
    db: Session, actor: Principal, relationship_id: uuid.UUID, vendor_document_id: uuid.UUID
) -> dict[str, str]:
    vendor = _relationship_vendor(db, relationship_id)
    row = db.execute(
        text(
            "SELECT org_id, document_id, filename FROM vendor_documents"
            " WHERE id = :id AND org_id = :o"
        ),
        {"id": vendor_document_id, "o": vendor},
    ).first()
    if row is None:
        raise NotAvailable()
    return _link(db, actor, row)
