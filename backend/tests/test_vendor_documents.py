"""Vendor compliance documents (D14, ADR-0004): upload, GoXL review, approval gates and
who may open which file."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import tenant_session
from app.core.principal import OrgKind
from tests.access_harness import Acx
from tests.test_vendor_bank import add, decide
from tests.test_vendors import (
    API,
    PDF,
    Vendor,
    accept_doc,
    act,
    buyer,
    invite,
    kyc,
    register,
    upload_doc,
    verify,
)


@pytest.fixture(scope="module")
def plat(acx: Acx) -> dict[str, str]:
    return acx.platform_admin()


def docs(acx: Acx, v: Vendor, **params: Any) -> list[dict[str, Any]]:
    return list(acx.client.get(f"{API}/vendors/me/documents", params=params, headers=v.h).json())


def open_link(acx: Acx, h: dict[str, str], path: str) -> Any:
    r = acx.client.post(f"{API}/{path}", headers=h)
    assert r.status_code == 200, r.text
    return acx.client.get(r.json()["url"], headers=h)


def test_upload_and_list(acx: Acx) -> None:
    v = register(acx)
    r = upload_doc(acx, v, "gst_certificate")
    assert r.status_code == 201, r.text
    doc = r.json()
    assert (doc["doc_type"], doc["status"], doc["file_type"]) == (
        "gst_certificate",
        "pending_review",
        "pdf",
    )
    assert doc["filename"] == "gst_certificate.pdf"
    r = upload_doc(acx, v, "certificate", title="ISO 9001:2015", valid_until="2027-03-31")
    assert r.status_code == 201 and r.json()["title"] == "ISO 9001:2015"
    assert [d["doc_type"] for d in docs(acx, v)] == ["gst_certificate", "certificate"]
    assert "vendors.document_uploaded" in [a for a, _ in acx.audit(v.org_id)]


@pytest.mark.parametrize(
    ("doc_type", "data", "form", "status"),
    [
        ("gst_certificate", b"MZ\x90\x00 an executable", {}, 422),
        ("gst_certificate", b"<html>hi</html>", {}, 422),
        ("pan_card", PDF + b"0" * (5 * 1024 * 1024), {}, 422),  # PAN limit is 5 MB
        ("other", PDF + b"0" * (10 * 1024 * 1024), {}, 413),  # over the 10 MB upload cap
        ("certificate", PDF, {}, 422),  # certificate needs a name
        ("cancelled_cheque", PDF, {}, 422),  # cheque needs its bank account
        ("pan_card", PDF, {"bank_account_id": "00000000-0000-4000-8000-000000000000"}, 422),
        ("aadhaar", PDF, {}, 422),
    ],
)
def test_refused_uploads(
    acx: Acx, doc_type: str, data: bytes, form: dict[str, str], status: int
) -> None:
    v = register(acx)
    assert upload_doc(acx, v, doc_type, data, **form).status_code == status


def test_new_copy_supersedes_and_withdraw(acx: Acx, plat: dict[str, str]) -> None:
    v = register(acx)
    first = upload_doc(acx, v, "gst_certificate").json()
    assert accept_doc(acx, plat, v, first["id"]) == 200
    second = upload_doc(acx, v, "gst_certificate").json()
    current = docs(acx, v)
    assert [d["id"] for d in current] == [second["id"]]
    old = {d["id"]: d["status"] for d in docs(acx, v, include_old=True)}
    assert old[first["id"]] == "superseded"
    r = acx.client.post(f"{API}/vendors/me/documents/{second['id']}/withdraw", headers=v.h)
    assert r.status_code == 204
    third = upload_doc(acx, v, "pan_card").json()
    assert accept_doc(acx, plat, v, third["id"]) == 200
    r = acx.client.post(f"{API}/vendors/me/documents/{third['id']}/withdraw", headers=v.h)
    assert r.status_code == 409  # accepted documents stay; upload a new one instead


def test_vendor_cannot_review_own_documents_even_in_sql(acx: Acx) -> None:
    v = register(acx)
    doc = upload_doc(acx, v, "pan_card").json()
    for sql, msg in (
        ("UPDATE vendor_documents SET status = 'accepted' WHERE id = :i", "done by the platform"),
        (
            "UPDATE vendor_documents SET doc_type = 'gst_certificate' WHERE id = :i",
            "cannot be changed",
        ),
    ):
        with pytest.raises(DBAPIError, match=msg):
            with tenant_session(org_id=v.org_id, org_kind=OrgKind.VENDOR) as db:
                db.execute(text(sql), {"i": doc["id"]})


def test_approval_needs_accepted_gst_and_pan(acx: Acx, plat: dict[str, str]) -> None:
    v = register(acx)
    r = acx.client.post(f"{API}/platform/vendors/{v.org_id}/approve", json={}, headers=plat)
    assert r.status_code == 409 and "gst certificate, pan card" in r.json()["detail"]
    gst = upload_doc(acx, v, "gst_certificate", valid_until="2020-01-01").json()  # expired
    assert gst["expired"] is True
    assert accept_doc(acx, plat, v, gst["id"]) == 200
    pan = upload_doc(acx, v, "pan_card").json()
    assert accept_doc(acx, plat, v, pan["id"], "reject") == 409  # reason required
    assert accept_doc(acx, plat, v, pan["id"], "reject", "blurred scan") == 200
    assert accept_doc(acx, plat, v, pan["id"]) == 409  # only pending documents are reviewed
    assert verify(acx, plat, v, docs=False) == 409  # expired GST and rejected PAN
    mine = {d["id"]: d for d in docs(acx, v)}
    assert mine[pan["id"]]["review_reason"] == "blurred scan"
    assert verify(acx, plat, v) == 200  # fresh copies uploaded and accepted


def test_bank_verification_needs_accepted_cheque(acx: Acx, plat: dict[str, str]) -> None:
    v, other = register(acx), register(acx)
    _, acc = add(acx, v)
    assert decide(acx, plat, v, acc["id"], "verify", cheque=False) == 409
    r = upload_doc(acx, other, "cancelled_cheque", bank_account_id=acc["id"])
    assert r.status_code == 404  # another vendor's account
    cheque = upload_doc(acx, v, "cancelled_cheque", bank_account_id=acc["id"]).json()
    assert cheque["bank_account_id"] == acc["id"]
    assert decide(acx, plat, v, acc["id"], "verify", cheque=False) == 409  # not reviewed yet
    assert accept_doc(acx, plat, v, cheque["id"]) == 200
    assert decide(acx, plat, v, acc["id"], "verify", cheque=False) == 200
    _, old = add(acx, v, account_number="44445555666")
    r = acx.client.post(f"{API}/vendors/me/bank-accounts/{old['id']}/deactivate", headers=v.h)
    assert r.status_code == 204
    assert upload_doc(acx, v, "cancelled_cheque", bank_account_id=old["id"]).status_code == 409


def test_vendor_and_platform_open_files_through_links(acx: Acx, plat: dict[str, str]) -> None:
    v, other = register(acx), register(acx)
    doc = upload_doc(acx, v, "gst_certificate").json()
    r = open_link(acx, v.h, f"vendors/me/documents/{doc['id']}/link")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert r.headers["content-disposition"] == 'attachment; filename="gst_certificate.pdf"'
    assert (
        acx.client.post(f"{API}/vendors/me/documents/{doc['id']}/link", headers=other.h).status_code
        == 404
    )
    link = acx.client.post(f"{API}/vendors/me/documents/{doc['id']}/link", headers=v.h).json()[
        "url"
    ]
    assert acx.client.get(link, headers=other.h).status_code == 404  # links are per user
    listed = acx.client.get(f"{API}/platform/vendors/{v.org_id}/documents", headers=plat).json()
    assert [d["id"] for d in listed] == [doc["id"]]
    r = open_link(acx, plat, f"platform/vendors/{v.org_id}/documents/{doc['id']}/link")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert (
        acx.client.get(f"{API}/platform/vendors/{v.org_id}/documents", headers=v.h).status_code
        == 404
    )


def test_buyer_sees_accepted_documents_after_vendor_accepts(acx: Acx, plat: dict[str, str]) -> None:
    b = buyer(acx)
    v = register(acx)
    kyc(acx, plat, v)
    _, acc = add(acx, v)
    cheque = upload_doc(acx, v, "cancelled_cheque", bank_account_id=acc["id"]).json()
    assert accept_doc(acx, plat, v, cheque["id"]) == 200
    pending = upload_doc(acx, v, "certificate", title="ISO 14001").json()
    rel = invite(acx, b, v)["id"]
    path = f"{API}/vendors/relationships/{rel}/documents"
    assert acx.client.get(path, headers=b.admin).json() == []  # invitation not accepted yet
    assert act(acx, v.h, f"vendors/me/relationships/{rel}/accept")[0] == 200
    shown = acx.client.get(path, headers=b.admin).json()
    assert sorted(d["doc_type"] for d in shown) == ["gst_certificate", "pan_card"]
    ids = {d["id"] for d in shown}
    assert cheque["id"] not in ids and pending["id"] not in ids  # no cheques, nothing unreviewed
    gst = next(d for d in shown if d["doc_type"] == "gst_certificate")
    r = open_link(acx, b.admin, f"vendors/relationships/{rel}/documents/{gst['id']}/link")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    r = acx.client.post(
        f"{API}/vendors/relationships/{rel}/documents/{cheque['id']}/link", headers=b.admin
    )
    assert r.status_code == 404
    # Another buyer, or staff without vendor rights, get nothing.
    b2 = buyer(acx)
    assert acx.client.get(path, headers=b2.admin).status_code == 404
    _, officer = acx.member(b, "procurement_officer")
    assert acx.client.get(path, headers=officer).status_code == 403
    assert "documents.downloaded" in [a for a, _ in acx.audit(b.org_id)]
