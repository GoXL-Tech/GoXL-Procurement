"""Store and serve files (spec: docs/implementation/module-specifications/documents.md).

The documents module enforces tenant isolation, ownership by module and file
validation. It does **not** decide who may see a business record: the owning module
checks its own permission and scope, then asks for a short-lived download link.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import NotAvailable
from app.core.principal import Principal
from app.core.registry_state import get_registry
from app.platform.audit.public import record
from app.platform.documents import sniff
from app.platform.documents.storage import ObjectStorage, build_storage

MAX_FILENAME = 120


class InvalidDocument(ValueError):
    """Refused upload: unknown purpose, wrong type, too large or empty."""


@dataclass(frozen=True)
class DocumentMeta:
    id: uuid.UUID
    org_id: uuid.UUID
    owner_module: str
    purpose: str
    subject_type: str | None
    subject_id: str | None
    safe_filename: str
    file_type: str
    content_type: str
    size_bytes: int
    sha256: str  # hex
    scan_status: str
    uploaded_at: datetime
    duplicate_of: uuid.UUID | None = None  # an earlier identical file on the same subject


_override: ObjectStorage | None = None


@lru_cache
def _configured_storage() -> ObjectStorage:
    return build_storage(get_settings())


def set_storage(adapter: ObjectStorage | None) -> None:
    """Replace the storage adapter (tests, alternative deployments); None restores the
    configured one."""
    global _override
    _override = adapter
    _configured_storage.cache_clear()


def storage() -> ObjectStorage:
    return _override or _configured_storage()


def safe_filename(original: str, file_type: str) -> str:
    """No paths, no control characters, a single extension that matches the real type."""
    name = original.replace("\\", "/").rsplit("/", 1)[-1]
    name = unicodedata.normalize("NFKC", name)
    name = "".join(c for c in name if unicodedata.category(c)[0] != "C")
    stem = name.split(".", 1)[0]  # drops every extension, so "x.pdf.exe" cannot survive
    stem = re.sub(r"[^A-Za-z0-9 _()&-]+", "_", stem).strip(" ._-") or "file"
    stem = re.sub(r"[ _]{2,}", "_", stem)[: MAX_FILENAME - 6]
    return f"{stem}.{sniff.EXTENSIONS[file_type]}"


def _meta(row: Any, duplicate_of: uuid.UUID | None = None) -> DocumentMeta:
    return DocumentMeta(
        id=row.id,
        org_id=row.org_id,
        owner_module=row.owner_module,
        purpose=row.purpose,
        subject_type=row.subject_type,
        subject_id=row.subject_id,
        safe_filename=row.safe_filename,
        file_type=row.file_type,
        content_type=row.content_type,
        size_bytes=int(row.size_bytes),
        sha256=bytes(row.sha256).hex(),
        scan_status=row.scan_status,
        uploaded_at=row.uploaded_at,
        duplicate_of=duplicate_of,
    )


COLUMNS = (
    "id, org_id, owner_module, purpose, subject_type, subject_id, safe_filename, file_type,"
    " content_type, size_bytes, sha256, scan_status, uploaded_at"
)


def store(
    db: Session,
    *,
    org_id: uuid.UUID,
    owner_module: str,
    purpose: str,
    filename: str,
    data: bytes,
    subject: tuple[str, str] | None,
    uploaded_by: uuid.UUID | None,
) -> DocumentMeta:
    """Validate and store a file for `org_id`, which must be the caller's tenant (RLS)."""
    spec = get_registry().document_purpose(owner_module, purpose)
    if spec is None:
        raise InvalidDocument(f"{owner_module} has no document purpose {purpose!r}")
    if not data:
        raise InvalidDocument("the file is empty")
    if len(data) > spec.max_mb * 1024 * 1024:
        raise InvalidDocument(f"the file is larger than {spec.max_mb} MB")
    file_type = sniff.resolve(sniff.detect(data), spec.types)
    if file_type is None:
        raise InvalidDocument(f"the file must be one of: {', '.join(spec.types)}")
    digest = hashlib.sha256(data).digest()
    subject_type, subject_id = subject if subject else (None, None)
    duplicate = db.scalar(
        text(
            "SELECT id FROM documents WHERE org_id = :o AND owner_module = :m"
            " AND subject_type IS NOT DISTINCT FROM :st AND subject_id IS NOT DISTINCT FROM :si"
            " AND sha256 = :h AND deleted_at IS NULL ORDER BY uploaded_at LIMIT 1"
        ),
        {"o": org_id, "m": owner_module, "st": subject_type, "si": subject_id, "h": digest},
    )
    doc_id = uuid.uuid4()
    key = f"{org_id}/{owner_module}/{doc_id}"
    # Kept for the record, without control characters (PostgreSQL refuses NUL bytes).
    original = "".join(c for c in (filename or "") if unicodedata.category(c)[0] != "C")
    original = original[:255] or "file"
    row = db.execute(
        text(
            "INSERT INTO documents (id, org_id, owner_module, purpose, subject_type,"  # noqa: S608
            " subject_id, original_filename, safe_filename, file_type, content_type,"
            " size_bytes, sha256, storage_key, uploaded_by) VALUES (:id, :o, :m, :p, :st,"
            f" :si, :orig, :safe, :ft, :ct, :size, :h, :key, :u) RETURNING {COLUMNS}"
        ),
        {
            "id": doc_id,
            "o": org_id,
            "m": owner_module,
            "p": purpose,
            "st": subject_type,
            "si": subject_id,
            "orig": original,
            "safe": safe_filename(original, file_type),
            "ft": file_type,
            "ct": sniff.CONTENT_TYPES[file_type],
            "size": len(data),
            "h": digest,
            "key": key,
            "u": uploaded_by,
        },
    ).one()
    # Written after the row so a refused insert leaves no file; a failed write rolls the
    # row back with the caller's transaction.
    storage().put(key, data)
    record(
        db,
        org_id=org_id,
        action="documents.stored",
        actor_user_id=uploaded_by,
        subject_type="document",
        subject_id=str(doc_id),
        data={"module": owner_module, "purpose": purpose, "type": file_type, "size": len(data)},
    )
    return _meta(row, uuid.UUID(str(duplicate)) if duplicate else None)


def get(db: Session, document_id: uuid.UUID, *, owner_module: str) -> DocumentMeta:
    """A file of the caller's own organisation, owned by `owner_module`. Another module's
    file, a deleted file or another organisation's file is NotAvailable."""
    row = db.execute(
        text(
            f"SELECT {COLUMNS} FROM documents WHERE id = :id AND owner_module = :m"  # noqa: S608
            " AND deleted_at IS NULL"
        ),
        {"id": document_id, "m": owner_module},
    ).first()
    if row is None:
        raise NotAvailable()
    return _meta(row)


def list_for_subject(
    db: Session, *, owner_module: str, subject: tuple[str, str]
) -> list[DocumentMeta]:
    rows = db.execute(
        text(
            f"SELECT {COLUMNS} FROM documents WHERE owner_module = :m"  # noqa: S608
            " AND subject_type = :st AND subject_id = :si AND deleted_at IS NULL"
            " ORDER BY uploaded_at"
        ),
        {"m": owner_module, "st": subject[0], "si": subject[1]},
    ).all()
    return [_meta(r) for r in rows]


def _shared(db: Session, document_id: uuid.UUID, org_id: uuid.UUID, owner_module: str) -> Any:
    row = db.execute(
        text("SELECT * FROM documents_shared_meta(:id, :o, :m)"),
        {"id": document_id, "o": org_id, "m": owner_module},
    ).first()
    if row is None:
        raise NotAvailable()
    return row


def shared_meta(
    db: Session, document_id: uuid.UUID, *, owner_module: str, document_org_id: uuid.UUID
) -> DocumentMeta:
    """Metadata of a file in another organisation. Only for an owning module that has
    already decided the caller may see it."""
    return _meta(_shared(db, document_id, document_org_id, owner_module))


def read_bytes(db: Session, document_id: uuid.UUID, *, owner_module: str) -> bytes:
    """For parsers / ai_gateway inside the owning module (own organisation only)."""
    row = db.execute(
        text(
            "SELECT storage_key FROM documents WHERE id = :id AND owner_module = :m"
            " AND deleted_at IS NULL"
        ),
        {"id": document_id, "m": owner_module},
    ).first()
    if row is None:
        raise NotAvailable()
    return storage().get(row.storage_key)


def soft_delete(
    db: Session, document_id: uuid.UUID, *, owner_module: str, actor: uuid.UUID | None
) -> None:
    meta = get(db, document_id, owner_module=owner_module)
    db.execute(
        text("UPDATE documents SET deleted_at = now(), deleted_by = :a WHERE id = :id"),
        {"a": actor, "id": document_id},
    )
    record(
        db,
        org_id=meta.org_id,
        action="documents.deleted",
        actor_user_id=actor,
        subject_type="document",
        subject_id=str(document_id),
        data={"module": owner_module, "purpose": meta.purpose},
    )


# -- download links -------------------------------------------------------------------------


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _sign(payload: bytes) -> bytes:
    key = hmac.new(
        get_settings().secret_key.encode(), b"documents:download-link", hashlib.sha256
    ).digest()
    return hmac.new(key, payload, hashlib.sha256).digest()


def download_link(
    db: Session,
    document_id: uuid.UUID,
    *,
    owner_module: str,
    principal: Principal,
    document_org_id: uuid.UUID | None = None,
    ttl_seconds: int | None = None,
) -> str:
    """A link only `principal` can use, for one file, expiring in at most five minutes.
    The owning module calls this after its own permission check. `document_org_id` is
    given when the file belongs to another organisation (sharing decided by the module).
    """
    org = document_org_id or principal.org_id
    if org == principal.org_id:
        get(db, document_id, owner_module=owner_module)
    else:
        _shared(db, document_id, org, owner_module)
    ttl = min(ttl_seconds or get_settings().document_link_ttl_seconds, 300)
    payload = json.dumps(
        {
            "d": str(document_id),
            "o": str(org),
            "m": owner_module,
            "u": str(principal.user_id),
            "e": int(time.time()) + ttl,
        },
        separators=(",", ":"),
    ).encode()
    record(
        db,
        org_id=principal.org_id,
        action="documents.link_issued",
        actor_user_id=principal.user_id,
        actor_org_id=principal.org_id,
        subject_type="document",
        subject_id=str(document_id),
        data={"module": owner_module, "document_org_id": str(org), "ttl": ttl},
    )
    return f"/api/v1/documents/download/{_b64(payload)}.{_b64(_sign(payload))}"


@dataclass(frozen=True)
class Download:
    filename: str
    content_type: str
    data: bytes


def open_link(db: Session, token: str, principal: Principal) -> Download:
    """Check a link (signature, expiry, user) and return the file. Any failure is
    NotAvailable, so a bad link reveals nothing."""
    try:
        body, sig = token.split(".", 1)
        payload = _unb64(body)
        if not hmac.compare_digest(_unb64(sig), _sign(payload)):
            raise ValueError("bad signature")
        claims = json.loads(payload)
        if int(claims["e"]) < time.time() or claims["u"] != str(principal.user_id):
            raise ValueError("expired or not this user")
        doc_id, org = uuid.UUID(claims["d"]), uuid.UUID(claims["o"])
        module = str(claims["m"])
    except (ValueError, KeyError, TypeError) as exc:
        raise NotAvailable() from exc
    row = _shared(db, doc_id, org, module)
    data = storage().get(row.storage_key)
    record(
        db,
        org_id=principal.org_id,
        action="documents.downloaded",
        actor_user_id=principal.user_id,
        actor_org_id=principal.org_id,
        subject_type="document",
        subject_id=str(doc_id),
        data={"module": module, "document_org_id": str(org)},
    )
    return Download(row.safe_filename, row.content_type, data)
