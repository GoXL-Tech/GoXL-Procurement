"""Documents (file storage) acceptance tests — spec documents.md §Tests."""

from __future__ import annotations

import io
import time
import uuid
import zipfile
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.config import ConfigurationError, Environment, Settings, get_settings
from app.core.db import owner_engine, tenant_session
from app.core.errors import NotAvailable
from app.core.modules import DocumentPurposeSpec
from app.core.principal import OrgKind
from app.main import create_app
from app.platform.documents import public as documents
from app.platform.documents.storage import LocalStorage, S3Storage, StorageError
from tests.conftest import Org, World

PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def office(kind: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml" if kind == "docx" else "xl/workbook.xml", "<x/>")
    return buf.getvalue()


def store(org: Org, data: bytes = PDF, *, purpose: str = "ref_attachment", **over: Any) -> Any:
    with tenant_session(org_id=org.id, org_kind=org.kind) as db:
        return documents.store(
            db,
            org_id=org.id,
            owner_module=over.pop("owner_module", "refmod"),
            purpose=purpose,
            filename=over.pop("filename", "Quote.pdf"),
            data=data,
            subject=over.pop("subject", ("ref_item", "1")),
            uploaded_by=over.pop("uploaded_by", None),
        )


def link(world: World, h: dict[str, str], doc_id: uuid.UUID, **kw: Any) -> str:
    p = world.principal(h)
    with tenant_session(org_id=p.org_id, org_kind=p.org_kind, user_id=p.user_id) as db:
        return documents.download_link(db, doc_id, owner_module="refmod", principal=p, **kw)


def audit(org_id: uuid.UUID) -> list[str]:
    with owner_engine().connect() as conn:
        return list(
            conn.execute(
                text("SELECT action FROM audit_events WHERE org_id = :o ORDER BY id"),
                {"o": org_id},
            ).scalars()
        )


def test_store_get_read_and_list(world: World) -> None:
    org = world.org()
    meta = store(org, filename="../../etc/Vendor Quote (final).pdf")
    assert (meta.file_type, meta.content_type) == ("pdf", "application/pdf")
    assert meta.safe_filename == "Vendor Quote (final).pdf"
    assert meta.size_bytes == len(PDF) and meta.scan_status == "not_scanned"
    with tenant_session(org_id=org.id, org_kind=org.kind) as db:
        assert documents.get(db, meta.id, owner_module="refmod").id == meta.id
        assert documents.read_bytes(db, meta.id, owner_module="refmod") == PDF
        listed = documents.list_for_subject(db, owner_module="refmod", subject=("ref_item", "1"))
        assert [m.id for m in listed] == [meta.id]
    assert "documents.stored" in audit(org.id)


@pytest.mark.parametrize(
    ("data", "purpose", "message"),
    [
        (b"MZ\x90\x00 executable", "ref_attachment", "must be one of"),
        (b"<html><script>alert(1)</script></html>", "ref_attachment", "must be one of"),
        (office("docx"), "ref_sheet", "must be one of"),  # Word file where a sheet is expected
        (b"PK\x03\x04 not really a zip", "ref_sheet", "must be one of"),
        (b"", "ref_attachment", "empty"),
        (PDF + b"0" * (1024 * 1024), "ref_attachment", "larger than 1 MB"),
        (PDF, "no_such_purpose", "no document purpose"),
    ],
)
def test_refused_uploads(world: World, data: bytes, purpose: str, message: str) -> None:
    with pytest.raises(documents.InvalidDocument, match=message):
        store(world.org(), data, purpose=purpose)


def test_type_comes_from_content_not_name(world: World) -> None:
    org = world.org()
    png = store(org, PNG, filename="invoice.pdf.exe")
    assert (png.file_type, png.safe_filename) == ("png", "invoice.png")
    sheet = store(org, office("xlsx"), purpose="ref_sheet", filename="boq")
    assert (sheet.file_type, sheet.safe_filename) == ("xlsx", "boq.xlsx")
    csv = store(org, "item,qty\nसीमेंट,10\n".encode(), purpose="ref_sheet", filename="a.txt")
    assert (csv.file_type, csv.safe_filename) == ("csv", "a.csv")
    odd = store(org, filename="\x00\x1f/..\\../ .pdf")
    assert odd.safe_filename == "file.pdf"


def test_duplicate_upload_detected(world: World) -> None:
    org = world.org()
    first = store(org)
    again = store(org)
    other_subject = store(org, subject=("ref_item", "2"))
    assert first.duplicate_of is None
    assert again.duplicate_of == first.id
    assert other_subject.duplicate_of is None


def test_other_tenant_and_other_module_cannot_read(world: World) -> None:
    a, b = world.org(), world.org()
    meta = store(a)
    with tenant_session(org_id=b.id, org_kind=b.kind) as db:
        with pytest.raises(NotAvailable):
            documents.get(db, meta.id, owner_module="refmod")
        with pytest.raises(NotAvailable):
            documents.read_bytes(db, meta.id, owner_module="refmod")
        assert db.scalar(text("SELECT count(*) FROM documents WHERE id = :i"), {"i": meta.id}) == 0
    with tenant_session(org_id=a.id, org_kind=a.kind) as db:
        with pytest.raises(NotAvailable):
            documents.get(db, meta.id, owner_module="refdep")  # not refdep's file
        with pytest.raises(DBAPIError):  # cannot store a file for another organisation
            with db.begin_nested():
                documents.store(
                    db,
                    org_id=b.id,
                    owner_module="refmod",
                    purpose="ref_attachment",
                    filename="x.pdf",
                    data=PDF,
                    subject=None,
                    uploaded_by=None,
                )


def test_download_link_is_user_bound_and_audited(world: World) -> None:
    org = world.org()
    meta = store(org)
    h = world.user(org)
    url = link(world, h, meta.id)
    r = world.client.get(url, headers=h)
    assert r.status_code == 200 and r.content == PDF
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"] == 'attachment; filename="Quote.pdf"'
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "no-store"
    assert world.client.get(url, headers=world.user(org)).status_code == 404  # colleague
    assert world.client.get(url).status_code == 401  # not signed in
    tampered = url[:-3] + ("AAA" if not url.endswith("AAA") else "BBB")
    assert world.client.get(tampered, headers=h).status_code == 404
    assert world.client.get(url.replace(".", ".x", 1), headers=h).status_code == 404
    actions = audit(org.id)
    assert "documents.link_issued" in actions and "documents.downloaded" in actions


def test_expired_and_deleted_links_fail(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    org = world.org()
    meta = store(org)
    h = world.user(org)
    url = link(world, h, meta.id, ttl_seconds=10_000)  # capped at five minutes
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 301)
    assert world.client.get(url, headers=h).status_code == 404
    monkeypatch.setattr(time, "time", real)
    assert world.client.get(url, headers=h).status_code == 200
    p = world.principal(h)
    with tenant_session(org_id=org.id, org_kind=org.kind) as db:
        documents.soft_delete(db, meta.id, owner_module="refmod", actor=p.user_id)
    assert world.client.get(url, headers=h).status_code == 404
    with tenant_session(org_id=org.id, org_kind=org.kind) as db:
        with pytest.raises(NotAvailable):
            documents.get(db, meta.id, owner_module="refmod")
    assert "documents.deleted" in audit(org.id)


def test_sharing_with_another_organisation_needs_the_owning_module(world: World) -> None:
    vendor, platform = world.org(OrgKind.VENDOR), world.org(OrgKind.PLATFORM)
    meta = store(vendor)
    h = world.user(platform)
    with pytest.raises(NotAvailable):  # without naming the file's organisation: refused
        link(world, h, meta.id)
    url = link(world, h, meta.id, document_org_id=vendor.id)
    assert world.client.get(url, headers=h).content == PDF
    p = world.principal(h)
    with tenant_session(org_id=platform.id, org_kind=OrgKind.PLATFORM) as db:
        with pytest.raises(NotAvailable):  # wrong module or wrong organisation
            documents.shared_meta(db, meta.id, owner_module="refdep", document_org_id=vendor.id)
        with pytest.raises(NotAvailable):
            documents.shared_meta(db, meta.id, owner_module="refmod", document_org_id=p.org_id)
        assert (
            documents.shared_meta(
                db, meta.id, owner_module="refmod", document_org_id=vendor.id
            ).safe_filename
            == "Quote.pdf"
        )


def test_documents_are_write_once(world: World) -> None:
    org = world.org()
    meta = store(org)
    with pytest.raises(DBAPIError, match="write-once"):
        with owner_engine().begin() as conn:
            conn.execute(
                text("UPDATE documents SET safe_filename = 'x.pdf' WHERE id = :i"), {"i": meta.id}
            )
    with tenant_session(org_id=org.id, org_kind=org.kind) as db:
        documents.soft_delete(db, meta.id, owner_module="refmod", actor=None)
    with pytest.raises(DBAPIError, match="cannot be restored"):
        with owner_engine().begin() as conn:
            conn.execute(
                text("UPDATE documents SET deleted_at = NULL WHERE id = :i"), {"i": meta.id}
            )


def test_local_storage_refuses_unsafe_keys_and_overwrites(tmp_path: Any) -> None:
    s = LocalStorage(str(tmp_path))
    good = f"{uuid.uuid4()}/refmod/{uuid.uuid4()}"
    s.put(good, b"x")
    assert s.get(good) == b"x"
    with pytest.raises(StorageError):
        s.put(good, b"y")
    for bad in ("../../etc/passwd", f"{uuid.uuid4()}/../{uuid.uuid4()}", "/abs/key"):
        with pytest.raises(StorageError):
            s.put(bad, b"x")


def test_manifest_rejects_unknown_document_types() -> None:
    with pytest.raises(ValidationError):
        DocumentPurposeSpec(id="x", types=("exe",))


def test_production_refuses_local_storage() -> None:
    base = {
        **get_settings().model_dump(),
        "environment": Environment.PRODUCTION,
        "secret_key": "k" * 40,
    }
    with pytest.raises(ConfigurationError, match="STORAGE_BACKEND"):
        create_app(settings=Settings(**base))


def test_the_file_bucket_behaves_as_the_local_store_does() -> None:
    exceptions = pytest.importorskip("botocore.exceptions")

    class Bucket:
        def __init__(self) -> None:
            self.files: dict[str, bytes] = {}

        def put_object(self, *, Bucket: str, Key: str, Body: bytes, IfNoneMatch: str) -> None:
            assert (Bucket, IfNoneMatch) == ("files", "*")
            if Key in self.files:
                raise exceptions.ClientError({"Error": {"Code": "PreconditionFailed"}}, "PutObject")
            self.files[Key] = Body

        def get_object(self, *, Bucket: str, Key: str) -> dict[str, io.BytesIO]:
            if Key not in self.files:
                raise exceptions.ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
            return {"Body": io.BytesIO(self.files[Key])}

    store = S3Storage(Bucket(), "files")
    key = f"{uuid.uuid4()}/tender_file/{uuid.uuid4()}"
    store.put(key, b"first")
    assert store.get(key) == b"first"
    with pytest.raises(StorageError, match="already exists"):
        store.put(key, b"second")
    assert store.get(key) == b"first"
    with pytest.raises(FileNotFoundError):
        store.get(f"{uuid.uuid4()}/tender_file/{uuid.uuid4()}")
    with pytest.raises(StorageError, match="invalid"):
        store.put("../outside", b"x")
