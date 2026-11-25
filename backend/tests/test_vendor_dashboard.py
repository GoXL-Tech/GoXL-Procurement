"""Vendor Portal dashboard (screen 14): own status, counts, action-required list."""

from __future__ import annotations

from typing import Any

import pytest

from tests.access_harness import Acx
from tests.test_vendor_bank import add, decide
from tests.test_vendors import (
    API,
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


def dash(acx: Acx, v: Vendor) -> dict[str, Any]:
    r = acx.client.get(f"{API}/vendors/me/dashboard", headers=v.h)
    assert r.status_code == 200, r.text
    return dict(r.json())


def kinds(d: dict[str, Any]) -> list[str]:
    return [a["kind"] for a in d["action_required"]]


def test_new_vendor_is_told_what_to_do(acx: Acx) -> None:
    v = register(acx)
    d = dash(acx, v)
    assert d["vendor"]["gstin"] == v.gstin and d["vendor"]["city"] == "Pune"
    assert d["verification"]["status"] == "pending_verification"
    assert kinds(d) == ["upload_document", "upload_document", "add_bank_account"]
    assert d["documents"]["missing_for_verification"] == ["gst_certificate", "pan_card"]
    # Procurement counts are unknown until those modules exist: null, never a fake zero.
    assert set(d["procurement"].values()) == {None}
    assert "new_rfq_invitations" in d["not_available_yet"]


def test_dashboard_follows_the_vendor_journey(acx: Acx, plat: dict[str, str]) -> None:
    v = register(acx)
    kyc(acx, plat, v)
    assert verify(acx, plat, v, docs=False) == 200
    _, acc = add(acx, v)
    d = dash(acx, v)
    assert kinds(d) == ["upload_cheque"]
    assert d["verification"]["status"] == "approved"
    assert d["bank_accounts"] == {
        "verified": 0,
        "pending": 1,
        "rejected": 0,
        "primary_verified": False,
    }
    assert decide(acx, plat, v, acc["id"], "verify") == 200
    b1, b2 = buyer(acx), buyer(acx)
    r1 = invite(acx, b1, v)["id"]
    r2 = invite(acx, b2, v)["id"]
    d = dash(acx, v)
    assert kinds(d) == ["invitation", "invitation"]
    assert d["bank_accounts"]["primary_verified"] is True
    assert act(acx, v.h, f"vendors/me/relationships/{r1}/accept")[0] == 200
    assert act(acx, v.h, f"vendors/me/relationships/{r2}/accept")[0] == 200
    assert act(acx, b1.admin, f"vendors/relationships/{r1}/approve")[0] == 200
    code, _ = act(acx, b2.admin, f"vendors/relationships/{r2}/request_info", reason="send ISO")
    assert code == 200
    d = dash(acx, v)
    assert d["buyers"]["approved"] == 1 and d["buyers"]["info_requested"] == 1
    assert d["action_required"] == [
        {
            "kind": "info_requested",
            "message": f"{acx_name(b2)} asked for more information: send ISO",
            "relationship_id": r2,
        },
    ]


def acx_name(b: Any) -> str:
    from sqlalchemy import text

    from app.core.db import owner_engine

    with owner_engine().connect() as conn:
        return str(
            conn.scalar(text("SELECT name FROM organisations WHERE id = :o"), {"o": b.org_id})
        )


def test_rejections_expiry_and_suspension_show_up(acx: Acx, plat: dict[str, str]) -> None:
    v = register(acx)
    gst = upload_doc(acx, v, "gst_certificate").json()
    assert accept_doc(acx, plat, v, gst["id"], "reject", "old address") == 200
    iso = upload_doc(acx, v, "certificate", title="ISO 9001", valid_until="2021-12-31").json()
    assert accept_doc(acx, plat, v, iso["id"]) == 200
    _, acc = add(acx, v)
    r = acx.client.post(
        f"{API}/platform/vendors/{v.org_id}/bank-accounts/{acc['id']}/reject",
        json={"reason": "name mismatch"},
        headers=plat,
    )
    assert r.status_code == 200
    messages = {a["kind"]: a["message"] for a in dash(acx, v)["action_required"]}
    assert messages["document_rejected"] == "GoXL rejected your gst certificate: old address"
    assert messages["document_expired"] == "Your ISO 9001 expired on 31 Dec 2021"
    assert messages["bank_rejected"].endswith(": name mismatch")
    kyc(acx, plat, v)
    assert verify(acx, plat, v, docs=False) == 200
    assert verify(acx, plat, v, "suspend", "GST cancelled") == 200
    d = dash(acx, v)
    assert d["action_required"][0] == {
        "kind": "verification",
        "message": "GoXL has suspended your account: GST cancelled",
    }


def test_dashboard_is_vendor_only_and_private(acx: Acx, plat: dict[str, str]) -> None:
    b = buyer(acx)
    assert acx.client.get(f"{API}/vendors/me/dashboard", headers=b.admin).status_code == 404
    assert acx.client.get(f"{API}/vendors/me/dashboard", headers=plat).status_code == 404
    v1, v2 = register(acx), register(acx)
    invite(acx, b, v1)
    assert dash(acx, v1)["buyers"]["invitations"] == 1
    assert dash(acx, v2)["buyers"]["total"] == 0  # another vendor's buyers never appear
