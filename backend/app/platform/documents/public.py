"""Public interface of the documents module (all modules may use it).

    store(db, *, org_id, owner_module, purpose, filename, data, subject, uploaded_by)
    get(db, document_id, *, owner_module)                      # own organisation only
    list_for_subject(db, *, owner_module, subject)
    read_bytes(db, document_id, *, owner_module)
    download_link(db, document_id, *, owner_module, principal, document_org_id=None)
    shared_meta(db, document_id, *, owner_module, document_org_id)
    soft_delete(db, document_id, *, owner_module, actor)

A module declares its purposes and allowed file types in its manifest
(`document_purposes`). Permission and scope checks are the owning module's job; this
module enforces tenant isolation, ownership by module and validation.
"""

from __future__ import annotations

from app.platform.documents.service import (
    DocumentMeta,
    InvalidDocument,
    download_link,
    get,
    list_for_subject,
    read_bytes,
    set_storage,
    shared_meta,
    soft_delete,
    store,
)
from app.platform.documents.storage import LocalStorage, ObjectStorage

__all__ = [
    "DocumentMeta",
    "InvalidDocument",
    "LocalStorage",
    "ObjectStorage",
    "download_link",
    "get",
    "list_for_subject",
    "read_bytes",
    "set_storage",
    "shared_meta",
    "soft_delete",
    "store",
]
