"""Vendor compliance documents (D14, ADR-0016): the vendor uploads once; each company
reviews them for itself; who may open which file."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import tenant_session
from app.core.principal import OrgKind
from tests.access_harness import Acx
from tests.vendor_helpers import (
    API,
    PDF,
    Vendor,
    act,
    add_account,
    buyer,
    invite,
    register,
    review_doc,
    staff,
    upload_doc,
)


def docs(acx: Acx, v: Vendor, **params: Any) -> list[dict[str, Any]]:
    return list(acx.client.get(f"{API}/vendors/me/documents", params=params, headers=v.h).json())


def company_docs(acx: Acx, h: dict[str, str], rel: str) -> list[dict[str, Any]]:
    r = acx.client.get(f"{API}/vendors/relationships/{rel}/documents", headers=h)
    assert r.status_code == 200, r.text
    return list(r.json())


def open_link(acx: Acx, h: dict[str, str], path: str) -> Any:
    r = acx.client.post(f"{API}/{path}", headers=h)
    assert r.status_code == 200, r.text
    return acx.client.get(r.json()["url"], headers=h)


def engaged(acx: Acx) -> tuple[Any, Vendor, str]:
    b = buyer(acx)
    v = register(acx)
    rel = invite(acx, b, v)["id"]
    assert act(acx, v.h, f"vendors/me/relationships/{rel}/accept")[0] == 200
    return b, v, rel


def test_upload_and_list(acx: Acx) -> None:
    v = register(acx)
    r = upload_doc(acx, v, "gst_certificate")
    assert r.status_code == 201, r.text
    doc = r.json()
    assert (doc["doc_type"], doc["status"], doc["file_type"]) == (
        "gst_certificate",
        "current",
        "pdf",
    )
    assert doc["filename"] == "gst_certificate.pdf" and doc["reviews"] == []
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
    assert upload_doc(acx, register(acx), doc_type, data, **form).status_code == status


def test_new_copy_supersedes_and_withdraw(acx: Acx) -> None:
    v = register(acx)
    first = upload_doc(acx, v, "gst_certificate").json()
    second = upload_doc(acx, v, "gst_certificate").json()
    assert [d["id"] for d in docs(acx, v)] == [second["id"]]
    old = {d["id"]: d["status"] for d in docs(acx, v, include_old=True)}
    assert old[first["id"]] == "superseded"
    path = f"{API}/vendors/me/documents"
    assert acx.client.post(f"{path}/{second['id']}/withdraw", headers=v.h).status_code == 204
    assert acx.client.post(f"{path}/{first['id']}/withdraw", headers=v.h).status_code == 409


def test_document_details_cannot_change_even_in_sql(acx: Acx) -> None:
    v = register(acx)
    doc = upload_doc(acx, v, "pan_card").json()
    acx.client.post(f"{API}/vendors/me/documents/{doc['id']}/withdraw", headers=v.h)
    for sql, msg in (
        (
            "UPDATE vendor_documents SET doc_type = 'gst_certificate' WHERE id = :i",
            "cannot be changed",
        ),
        ("UPDATE vendor_documents SET status = 'current' WHERE id = :i", "cannot be restored"),
    ):
        with pytest.raises(DBAPIError, match=msg):
            with tenant_session(org_id=v.org_id, org_kind=OrgKind.VENDOR) as db:
                db.execute(text(sql), {"i": doc["id"]})


def test_company_sees_documents_after_vendor_accepts_and_reviews_them(acx: Acx) -> None:
    b = buyer(acx)
    v = register(acx)
    gst = upload_doc(acx, v, "gst_certificate").json()
    rel = invite(acx, b, v)["id"]
    r = acx.client.get(f"{API}/vendors/relationships/{rel}/documents", headers=b.admin)
    assert r.json() == []  # invitation not accepted yet
    assert act(acx, v.h, f"vendors/me/relationships/{rel}/accept")[0] == 200
    shown = company_docs(acx, b.admin, rel)
    assert [(d["id"], d["review"]) for d in shown] == [(gst["id"], None)]
    assert review_doc(acx, b.admin, rel, gst["id"], "reject") == 409  # reason required
    assert review_doc(acx, b.admin, rel, gst["id"], "reject", "old address") == 200
    shown = company_docs(acx, b.admin, rel)
    assert (shown[0]["review"], shown[0]["review_reason"]) == ("rejected", "old address")
    # The vendor sees which company said what.
    mine = docs(acx, v)[0]["reviews"]
    assert [(x["decision"], x["reason"]) for x in mine] == [("rejected", "old address")]
    assert "vendors.document_rejected" in [a for a, _ in acx.audit(b.org_id)]
    # Another company's review is separate.
    b2 = buyer(acx)
    rel2 = invite(acx, b2, v)["id"]
    assert act(acx, v.h, f"vendors/me/relationships/{rel2}/accept")[0] == 200
    assert company_docs(acx, b2.admin, rel2)[0]["review"] is None
    assert review_doc(acx, b2.admin, rel2, gst["id"]) == 200
    assert company_docs(acx, b.admin, rel)[0]["review"] == "rejected"


def test_cheques_only_for_checkers_and_finance(acx: Acx) -> None:
    b, v, rel = engaged(acx)
    _, acc = add_account(acx, v)
    cheque = upload_doc(acx, v, "cancelled_cheque", bank_account_id=acc["id"]).json()
    pan = upload_doc(acx, v, "pan_card").json()
    viewer = staff(acx, b, "vendors.view")
    assert [d["id"] for d in company_docs(acx, viewer, rel)] == [pan["id"]]
    path = f"vendors/relationships/{rel}/documents/{cheque['id']}/link"
    assert act(acx, viewer, path)[0] == 404
    finance = acx.member(b, "accounts_finance")[1]
    finance_viewer = staff(acx, b, "vendors.view", "vendors.bank.view")
    assert cheque["id"] in {d["id"] for d in company_docs(acx, finance_viewer, rel)}
    # Accounts / Finance alone sees bank details but not the vendor list (no vendors.view).
    r = acx.client.get(f"{API}/vendors/relationships/{rel}/documents", headers=finance)
    assert r.status_code == 403
    r = open_link(acx, b.admin, path)  # Super Admin holds every right
    assert r.status_code == 200 and r.content.startswith(b"%PDF")


def test_files_open_only_through_personal_links(acx: Acx) -> None:
    b, v, rel = engaged(acx)
    other = register(acx)
    doc = upload_doc(acx, v, "gst_certificate").json()
    r = open_link(acx, v.h, f"vendors/me/documents/{doc['id']}/link")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert r.headers["content-disposition"] == 'attachment; filename="gst_certificate.pdf"'
    own = f"{API}/vendors/me/documents/{doc['id']}/link"
    assert acx.client.post(own, headers=other.h).status_code == 404
    url = acx.client.post(own, headers=v.h).json()["url"]
    assert acx.client.get(url, headers=other.h).status_code == 404  # links are per person
    r = open_link(acx, b.admin, f"vendors/relationships/{rel}/documents/{doc['id']}/link")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert "documents.downloaded" in [a for a, _ in acx.audit(b.org_id)]
    b2 = buyer(acx)
    path = f"{API}/vendors/relationships/{rel}/documents"
    assert acx.client.get(path, headers=b2.admin).status_code == 404
    officer = staff(acx, b)
    assert acx.client.get(path, headers=officer).status_code == 403


def test_expired_gst_does_not_count_for_the_check(acx: Acx) -> None:
    b, v, rel = engaged(acx)
    gst = upload_doc(acx, v, "gst_certificate", valid_until="2020-01-01").json()
    assert gst["expired"] is True
    pan = upload_doc(acx, v, "pan_card").json()
    assert review_doc(acx, b.admin, rel, gst["id"]) == 200
    assert review_doc(acx, b.admin, rel, pan["id"]) == 200
    code, body = act(acx, b.admin, f"vendors/relationships/{rel}/check/mark_checked")
    assert code == 409 and "gst certificate" in body["detail"]
    fresh = upload_doc(acx, v, "gst_certificate").json()
    assert review_doc(acx, b.admin, rel, fresh["id"]) == 200
    assert act(acx, b.admin, f"vendors/relationships/{rel}/check/mark_checked")[0] == 200
