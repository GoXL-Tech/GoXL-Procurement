"""Vendor Portal dashboard (screen 14): status with each company, counts and the
action-required list."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text

from app.core.db import owner_engine
from tests.access_harness import Acx, Buyer
from tests.vendor_helpers import (
    API,
    Vendor,
    act,
    add_account,
    buyer,
    check,
    invite,
    register,
    review_doc,
    upload_doc,
    verify_account,
)


def dash(acx: Acx, v: Vendor) -> dict[str, Any]:
    r = acx.client.get(f"{API}/vendors/me/dashboard", headers=v.h)
    assert r.status_code == 200, r.text
    return dict(r.json())


def kinds(d: dict[str, Any]) -> list[str]:
    return [a["kind"] for a in d["action_required"]]


def company_name(b: Buyer) -> str:
    with owner_engine().connect() as conn:
        return str(
            conn.scalar(text("SELECT name FROM organisations WHERE id = :o"), {"o": b.org_id})
        )


def test_new_vendor_is_told_what_to_do(acx: Acx) -> None:
    v = register(acx)
    d = dash(acx, v)
    assert d["vendor"]["gstin"] == v.gstin and d["vendor"]["city"] == "Pune"
    assert "verification" not in d  # no GoXL verification any more
    assert kinds(d) == ["upload_document", "upload_document", "add_bank_account"]
    assert d["documents"]["missing"] == ["gst_certificate", "pan_card"]
    # Procurement counts are unknown until those modules exist: null, never a fake zero.
    assert set(d["procurement"].values()) == {None}
    assert "new_rfq_invitations" in d["not_available_yet"]


def test_dashboard_follows_the_vendor_journey(acx: Acx) -> None:
    v = register(acx)
    b1, b2 = buyer(acx), buyer(acx)
    r1 = invite(acx, b1, v)["id"]
    r2 = invite(acx, b2, v)["id"]
    d = dash(acx, v)
    assert kinds(d).count("invitation") == 2
    assert act(acx, v.h, f"vendors/me/relationships/{r1}/accept")[0] == 200
    assert act(acx, v.h, f"vendors/me/relationships/{r2}/accept")[0] == 200
    assert check(acx, b1.admin, b1, v, r1) == 200
    d = dash(acx, v)
    assert d["companies"]["being_checked"] == 1 and d["companies"]["awaiting_final_approval"] == 1
    assert act(acx, b1.admin, f"vendors/relationships/{r1}/approve")[0] == 200
    code, _ = act(acx, b2.admin, f"vendors/relationships/{r2}/check/request_info", reason="ISO?")
    assert code == 200
    _, acc = add_account(acx, v)
    assert "upload_cheque" in kinds(dash(acx, v))
    assert verify_account(acx, b1.admin, v, r1, acc["id"]) == 200
    d = dash(acx, v)
    assert d["companies"]["approved"] == 1 and d["companies"]["info_requested"] == 1
    assert d["bank_accounts"] == {"active": 1, "verified_by_companies": 1}
    assert d["action_required"] == [
        {
            "kind": "info_requested",
            "message": f"{company_name(b2)} asked for more information: ISO?",
            "relationship_id": r2,
        }
    ]


def test_rejections_and_expiry_show_up(acx: Acx) -> None:
    v = register(acx)
    b = buyer(acx)
    rel = invite(acx, b, v)["id"]
    assert act(acx, v.h, f"vendors/me/relationships/{rel}/accept")[0] == 200
    gst = upload_doc(acx, v, "gst_certificate").json()
    assert review_doc(acx, b.admin, rel, gst["id"], "reject", "old address") == 200
    upload_doc(acx, v, "certificate", title="ISO 9001", valid_until="2021-12-31")
    _, acc = add_account(acx, v)
    cheque = upload_doc(acx, v, "cancelled_cheque", bank_account_id=acc["id"]).json()
    assert review_doc(acx, b.admin, rel, cheque["id"]) == 200
    path = f"vendors/relationships/{rel}/bank-accounts/{acc['id']}/reject"
    assert act(acx, b.admin, path, reason="name mismatch")[0] == 200
    name = company_name(b)
    messages = {a["kind"]: a["message"] for a in dash(acx, v)["action_required"]}
    assert messages["document_rejected"] == f"{name} rejected your gst certificate: old address"
    assert messages["document_expired"] == "Your ISO 9001 expired on 31 Dec 2021"
    assert messages["bank_rejected"] == (
        f"{name} rejected bank account State Bank of India XXXX7890: name mismatch"
    )
    # A replaced document no longer shows its old rejection.
    upload_doc(acx, v, "gst_certificate")
    assert "document_rejected" not in kinds(dash(acx, v))


def test_dashboard_is_vendor_only_and_private(acx: Acx) -> None:
    b = buyer(acx)
    assert acx.client.get(f"{API}/vendors/me/dashboard", headers=b.admin).status_code == 404
    v1, v2 = register(acx), register(acx)
    invite(acx, b, v1)
    assert dash(acx, v1)["companies"]["invitations"] == 1
    assert dash(acx, v2)["companies"]["total"] == 0  # another vendor's companies never appear
