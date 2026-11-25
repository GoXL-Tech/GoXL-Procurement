"""Vendor compliance documents: the vendor uploads once; each company reviews them for
itself (ADR-0016, D14).

- The vendor uploads GST certificate, PAN card, cancelled cheques (one per bank account),
  certificates (with name and optional expiry) and other files. A new GST certificate,
  PAN or cheque for the same account supersedes the previous one.
- Each company that is checking or working with the vendor sees its current documents,
  and a step-1 checker (`vendors.relationship.check`) accepts or rejects each one for
  that company only. Cheques are shown only to people who check vendors or see bank
  details.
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
REQUIRED_FOR_CHECK = ("gst_certificate", "pan_card")  # D14
CHECKER_PERMISSIONS = frozenset({"vendors.relationship.check", "vendors.bank.view"})

COLUMNS = (
    "d.id, d.doc_type, d.bank_account_id, d.title, d.valid_until, d.filename, d.file_type,"
    " d.size_bytes, d.status, d.created_at"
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
    """The vendor's documents, each with every company's review of it (company name,
    decision, reason) — the vendor's own data, so it may see them all."""
    rows = db.execute(
        text(
            f"SELECT {COLUMNS} FROM vendor_documents d WHERE d.org_id = :o"  # noqa: S608
            " AND (:old OR d.status = 'current') ORDER BY d.created_at"
        ),
        {"o": principal.org_id, "old": include_old},
    ).mappings()
    docs = [_row(r) for r in rows]
    reviews: dict[Any, list[dict[str, Any]]] = {}
    for r in db.execute(
        text(
            "SELECT v.vendor_document_id, r.buyer_name, v.decision, v.reason, v.reviewed_at"
            " FROM vendor_document_reviews v JOIN buyer_vendor_relationships r"
            "   ON r.org_id = v.org_id AND r.vendor_org_id = v.vendor_org_id"
            " WHERE v.vendor_org_id = :o ORDER BY v.reviewed_at"
        ),
        {"o": principal.org_id},
    ).mappings():
        reviews.setdefault(r["vendor_document_id"], []).append(
            {k: r[k] for k in ("buyer_name", "decision", "reason", "reviewed_at")}
        )
    for d in docs:
        d["reviews"] = reviews.get(d["id"], [])
    return docs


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
                " AND bank_account_id IS NOT DISTINCT FROM :b AND status = 'current'"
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
    if status != "current":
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


# -- buyer company --------------------------------------------------------------------------


def _relationship_vendor(db: Session, relationship_id: uuid.UUID) -> uuid.UUID:
    vendor = db.scalar(
        text("SELECT vendor_org_id FROM buyer_vendor_relationships WHERE id = :id"),
        {"id": relationship_id},
    )
    if vendor is None:
        raise NotAvailable()
    return uuid.UUID(str(vendor))


def _may_see_cheques(principal: Principal) -> bool:
    return bool(CHECKER_PERMISSIONS & principal.permissions)


def buyer_documents(
    db: Session, principal: Principal, relationship_id: uuid.UUID
) -> list[dict[str, Any]]:
    """The vendor's current documents with this company's review. RLS returns nothing
    while the vendor has not accepted the invitation."""
    vendor = _relationship_vendor(db, relationship_id)
    rows = db.execute(
        text(
            f"SELECT {COLUMNS}, v.decision AS review, v.reason AS review_reason,"  # noqa: S608
            " v.reviewed_at FROM vendor_documents d"
            " LEFT JOIN vendor_document_reviews v"
            "   ON v.vendor_document_id = d.id AND v.org_id = :buyer"
            " WHERE d.org_id = :o ORDER BY d.created_at"
        ),
        {"o": vendor, "buyer": principal.org_id},
    ).mappings()
    show_cheques = _may_see_cheques(principal)
    return [_row(r) for r in rows if show_cheques or r["doc_type"] != "cancelled_cheque"]


def _buyer_doc(
    db: Session, principal: Principal, relationship_id: uuid.UUID, vendor_document_id: uuid.UUID
) -> Any:
    vendor = _relationship_vendor(db, relationship_id)
    row = db.execute(
        text(
            "SELECT id, org_id, document_id, filename, doc_type FROM vendor_documents"
            " WHERE id = :id AND org_id = :o"
        ),
        {"id": vendor_document_id, "o": vendor},
    ).first()
    if row is None or (row.doc_type == "cancelled_cheque" and not _may_see_cheques(principal)):
        raise NotAvailable()
    return row


def buyer_link(
    db: Session, principal: Principal, relationship_id: uuid.UUID, vendor_document_id: uuid.UUID
) -> dict[str, str]:
    return _link(db, principal, _buyer_doc(db, principal, relationship_id, vendor_document_id))


def review(
    db: Session,
    actor: Principal,
    relationship_id: uuid.UUID,
    vendor_document_id: uuid.UUID,
    *,
    action: str,
    reason: str | None,
) -> str:
    """Step-1 checker accepts or rejects a document for this company only. A later
    decision replaces an earlier one (both are in the audit log)."""
    decision = {"accept": "accepted", "reject": "rejected"}[action]
    if decision == "rejected" and not (reason and reason.strip()):
        raise Conflict("a reason is required")
    row = _buyer_doc(db, actor, relationship_id, vendor_document_id)
    db.execute(
        text(
            "INSERT INTO vendor_document_reviews (org_id, vendor_document_id, vendor_org_id,"
            " decision, reason, reviewed_by) VALUES (:o, :d, :v, :dec, :r, :u)"
            " ON CONFLICT (org_id, vendor_document_id) DO UPDATE SET decision = :dec,"
            " reason = :r, reviewed_by = :u, reviewed_at = now()"
        ),
        {
            "o": actor.org_id,
            "d": row.id,
            "v": row.org_id,
            "dec": decision,
            "r": reason,
            "u": actor.user_id,
        },
    )
    record(
        db,
        org_id=actor.org_id,
        action=f"vendors.document_{decision}",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="vendor_document",
        subject_id=str(row.id),
        data={"vendor_org_id": str(row.org_id), "doc_type": row.doc_type, "reason": reason},
    )
    return decision


def missing_for_check(db: Session, vendor_org_id: uuid.UUID) -> list[str]:
    """Required documents (D14) without a current, unexpired copy that THIS company (the
    session's tenant) has accepted."""
    have = set(
        db.scalars(
            text(
                "SELECT d.doc_type FROM vendor_documents d JOIN vendor_document_reviews v"
                "   ON v.vendor_document_id = d.id AND v.org_id = app_current_org()"
                " WHERE d.org_id = :o AND d.status = 'current' AND v.decision = 'accepted'"
                " AND (d.valid_until IS NULL OR d.valid_until >= current_date)"
            ),
            {"o": vendor_org_id},
        )
    )
    return [t for t in REQUIRED_FOR_CHECK if t not in have]


def has_accepted_cheque(db: Session, vendor_org_id: uuid.UUID, bank_account_id: uuid.UUID) -> bool:
    """This company has accepted a current cancelled cheque for the account."""
    return bool(
        db.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM vendor_documents d JOIN vendor_document_reviews v"
                "   ON v.vendor_document_id = d.id AND v.org_id = app_current_org()"
                " WHERE d.org_id = :o AND d.bank_account_id = :b"
                " AND d.doc_type = 'cancelled_cheque' AND d.status = 'current'"
                " AND v.decision = 'accepted')"
            ),
            {"o": vendor_org_id, "b": bank_account_id},
        )
    )
