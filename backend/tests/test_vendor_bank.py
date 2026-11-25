"""Vendor bank accounts (ADR-0004, D15): encrypted at rest, verified by GoXL, visible to a
buyer's finance users only with an approved relationship, every full view audited."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.config import ConfigurationError, Environment, Settings, get_settings
from app.core.crypto import CryptoError, FieldCipher, parse_keys
from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind
from app.main import create_app
from app.modules.vendors.public import payment_account
from tests.access_harness import Acx, Buyer
from tests.test_vendors import (
    API,
    Vendor,
    accept_doc,
    act,
    approved_relationship,
    buyer,
    invite,
    register,
    upload_doc,
)

NUMBER = "001234567890"


@pytest.fixture(scope="module")
def plat(acx: Acx) -> dict[str, str]:
    return acx.platform_admin()


def add(acx: Acx, v: Vendor, **over: Any) -> tuple[int, Any]:
    body = {
        "account_holder": "Shree Steel Traders",
        "bank_name": "State Bank of India",
        "branch": "Pune Camp",
        "ifsc": "sbin0001234",
        "account_type": "current",
        "account_number": "0012 3456 7890",
        **over,
    }
    r = acx.client.post(f"{API}/vendors/me/bank-accounts", json=body, headers=v.h)
    return r.status_code, r.json() if r.content else None


def decide(
    acx: Acx,
    plat: dict[str, str],
    v: Vendor,
    acc: str,
    action: str,
    *,
    cheque: bool = True,
    **body: Any,
) -> int:
    if action == "verify" and cheque:  # D14: an accepted cancelled cheque for the account
        r = upload_doc(acx, v, "cancelled_cheque", bank_account_id=acc)
        if r.status_code == 201:
            assert accept_doc(acx, plat, v, r.json()["id"]) == 200
    return acx.client.post(
        f"{API}/platform/vendors/{v.org_id}/bank-accounts/{acc}/{action}", json=body, headers=plat
    ).status_code


def finance(acx: Acx, b: Buyer) -> dict[str, str]:
    return acx.member(b, "accounts_finance")[1]


def reveal(acx: Acx, h: dict[str, str], rel: str, acc: str, reason: str = "payment run") -> Any:
    return acx.client.post(
        f"{API}/vendors/relationships/{rel}/bank-accounts/{acc}/reveal",
        json={"reason": reason},
        headers=h,
    )


def test_account_number_is_encrypted_and_masked(acx: Acx) -> None:
    v = register(acx)
    code, acc = add(acx, v)
    assert code == 201, acc
    assert acc["account_number_masked"] == "XXXX7890"
    assert acc["status"] == "pending_verification"
    assert acc["is_primary"] is True  # the first account is primary
    assert acc["ifsc"] == "SBIN0001234"
    assert "account_number" not in acc and "account_number_enc" not in acc
    with owner_engine().connect() as conn:
        raw = (
            conn.execute(text("SELECT * FROM vendor_bank_accounts WHERE id = :i"), {"i": acc["id"]})
            .mappings()
            .one()
        )
    stored = b" ".join(
        bytes(v) if isinstance(v, (bytes, memoryview)) else str(v).encode() for v in raw.values()
    )
    assert NUMBER.encode() not in stored  # never stored in clear, not even by the owner role
    listed = acx.client.get(f"{API}/vendors/me/bank-accounts", headers=v.h).json()
    assert NUMBER not in str(listed)
    assert (
        "vendors.bank_account_added",
        {"ifsc": "SBIN0001234", "last4": "7890", "primary": True},
    ) in acx.audit(v.org_id)


@pytest.mark.parametrize(
    "over",
    [
        {"ifsc": "SBIN1001234"},  # 5th character must be 0
        {"account_number": "12345"},
        {"account_number": "12345678901234567890"},
        {"account_number": "ABCDEFGHIJ"},
        {"account_type": "nre"},
    ],
)
def test_bank_details_validated(acx: Acx, over: dict[str, Any]) -> None:
    v = register(acx)
    assert add(acx, v, **over)[0] == 422


def test_duplicate_and_primary_and_deactivate(acx: Acx) -> None:
    v = register(acx)
    _, first = add(acx, v)
    assert add(acx, v)[0] == 409  # same account twice
    _, second = add(acx, v, account_number="99887766554", make_primary=True)
    accounts = {
        a["id"]: a for a in acx.client.get(f"{API}/vendors/me/bank-accounts", headers=v.h).json()
    }
    assert accounts[second["id"]]["is_primary"] and not accounts[first["id"]]["is_primary"]
    r = acx.client.post(f"{API}/vendors/me/bank-accounts/{first['id']}/make-primary", headers=v.h)
    assert r.status_code == 204
    r = acx.client.post(f"{API}/vendors/me/bank-accounts/{first['id']}/deactivate", headers=v.h)
    assert r.status_code == 204
    after = {
        a["id"]: a for a in acx.client.get(f"{API}/vendors/me/bank-accounts", headers=v.h).json()
    }
    assert after[first["id"]]["status"] == "inactive" and not after[first["id"]]["is_primary"]
    r = acx.client.post(f"{API}/vendors/me/bank-accounts/{first['id']}/make-primary", headers=v.h)
    assert r.status_code == 409
    assert add(acx, v)[0] == 201  # a deactivated account can be added again (re-verified)


def test_vendor_cannot_verify_or_edit_details_even_in_sql(acx: Acx) -> None:
    v = register(acx)
    _, acc = add(acx, v)
    for sql, msg in (
        (
            "UPDATE vendor_bank_accounts SET status = 'verified' WHERE id = :i",
            "set by the platform",
        ),
        ("UPDATE vendor_bank_accounts SET ifsc = 'HDFC0000001' WHERE id = :i", "cannot be changed"),
    ):
        with pytest.raises(DBAPIError, match=msg):
            with tenant_session(org_id=v.org_id, org_kind=OrgKind.VENDOR) as db:
                db.execute(text(sql), {"i": acc["id"]})


def test_other_vendor_cannot_touch_account(acx: Acx) -> None:
    v1, v2 = register(acx), register(acx)
    _, acc = add(acx, v1)
    r = acx.client.post(f"{API}/vendors/me/bank-accounts/{acc['id']}/deactivate", headers=v2.h)
    assert r.status_code == 404
    assert acx.client.get(f"{API}/vendors/me/bank-accounts", headers=v2.h).json() == []


def test_platform_verification_reveal_and_fraud_signal(acx: Acx, plat: dict[str, str]) -> None:
    v1, v2 = register(acx), register(acx)
    unique = f"7{uuid.uuid4().int % 10**11:011d}"
    _, acc = add(acx, v1, account_number=unique)
    add(acx, v2, account_number=unique)  # same bank account number on a different vendor
    listed = acx.client.get(
        f"{API}/platform/vendors/{v1.org_id}/bank-accounts", headers=plat
    ).json()
    assert listed[0]["used_by_other_vendors"] == 1
    assert unique not in str(listed)
    r = acx.client.post(
        f"{API}/platform/vendors/{v1.org_id}/bank-accounts/{acc['id']}/reveal",
        json={"reason": "compare with cancelled cheque"},
        headers=plat,
    )
    assert r.status_code == 200 and r.json()["account_number"] == unique
    assert r.headers["cache-control"] == "no-store"
    assert decide(acx, plat, v1, acc["id"], "reject") == 409  # reason required
    assert decide(acx, plat, v1, acc["id"], "verify") == 200
    assert decide(acx, plat, v1, acc["id"], "verify") == 409  # only pending accounts
    actions = [a for a, _ in acx.audit(v1.org_id)]
    assert "vendors.bank_details_viewed" in actions and "vendors.bank_account_verified" in actions
    # Tenants never reach platform bank routes.
    assert (
        acx.client.get(
            f"{API}/platform/vendors/{v1.org_id}/bank-accounts", headers=v1.h
        ).status_code
        == 404
    )


def test_buyer_finance_sees_verified_accounts_only_when_approved(
    acx: Acx, plat: dict[str, str]
) -> None:
    b, v, rel = approved_relationship(acx, plat)
    _, verified = add(acx, v)
    _, pending = add(acx, v, account_number="55554444333")
    assert decide(acx, plat, v, verified["id"], "verify") == 200
    fin = finance(acx, b)
    path = f"{API}/vendors/relationships/{rel}/bank-accounts"
    listed = acx.client.get(path, headers=fin).json()
    assert [a["id"] for a in listed] == [verified["id"]]  # the pending account is held back
    assert NUMBER not in str(listed)
    r = reveal(acx, fin, rel, verified["id"])
    assert r.status_code == 200 and r.json()["account_number"] == NUMBER
    assert reveal(acx, fin, rel, pending["id"]).status_code == 404
    assert any(
        a == "vendors.bank_details_viewed" and d["reason"] == "payment run"
        for a, d in acx.audit(b.org_id)
    )
    # Not finance: no access, not even the Super Admin.
    assert acx.client.get(path, headers=b.admin).status_code == 403
    _, officer = acx.member(b, "procurement_officer")
    assert reveal(acx, officer, rel, verified["id"]).status_code == 403
    # Relationship suspended: bank details disappear.
    assert act(acx, b.admin, f"vendors/relationships/{rel}/suspend", reason="dispute")[0] == 200
    assert acx.client.get(path, headers=fin).json() == []
    assert reveal(acx, fin, rel, verified["id"]).status_code == 404


def test_unapproved_or_other_buyer_sees_nothing(acx: Acx, plat: dict[str, str]) -> None:
    _, v, rel = approved_relationship(acx, plat)
    _, acc = add(acx, v)
    assert decide(acx, plat, v, acc["id"], "verify") == 200
    b2 = buyer(acx)
    pending_rel = invite(acx, b2, v)["id"]  # invited, not approved
    fin2 = finance(acx, b2)
    assert (
        acx.client.get(
            f"{API}/vendors/relationships/{pending_rel}/bank-accounts", headers=fin2
        ).json()
        == []
    )
    assert reveal(acx, fin2, pending_rel, acc["id"]).status_code == 404
    # b2 cannot use b1's relationship id.
    assert (
        acx.client.get(f"{API}/vendors/relationships/{rel}/bank-accounts", headers=fin2).status_code
        == 404
    )
    with tenant_session(org_id=b2.org_id, org_kind=OrgKind.BUYER) as db:
        assert db.scalar(text("SELECT count(*) FROM vendor_bank_accounts")) == 0


def test_payment_account_held_until_verified(acx: Acx, plat: dict[str, str]) -> None:
    b, v, _ = approved_relationship(acx, plat)
    _, acc = add(acx, v)

    def pay() -> Any:
        with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER, user_id=b.admin_id) as db:
            return payment_account(
                db, b.org_id, v.org_id, actor_user_id=b.admin_id, purpose="payment"
            )

    assert pay() is None  # not verified yet: payment held
    assert decide(acx, plat, v, acc["id"], "verify") == 200
    account = pay()
    assert account is not None and account.account_number == NUMBER
    # The vendor switches to a new account: payments are held again until GoXL verifies it.
    _, new = add(acx, v, account_number="11112222333", make_primary=True)
    assert pay() is None
    assert decide(acx, plat, v, new["id"], "verify") == 200
    account = pay()
    assert account is not None and account.account_number == "11112222333"
    assert [a for a, _ in acx.audit(b.org_id)].count("vendors.bank_details_used") == 2


def test_ciphertext_bound_to_its_row(acx: Acx) -> None:
    v = register(acx)
    _, a1 = add(acx, v)
    _, a2 = add(acx, v, account_number="99990000111")
    with owner_engine().connect() as conn:
        enc = conn.scalar(
            text("SELECT account_number_enc FROM vendor_bank_accounts WHERE id = :i"),
            {"i": a1["id"]},
        )
    from app.core.crypto import field_cipher

    aad_other = f"vendor_bank_account:{v.org_id}:{a2['id']}".encode()
    with pytest.raises(CryptoError):
        field_cipher().decrypt(bytes(enc), aad_other)  # copied into another row: refused


def test_key_rotation_and_validation() -> None:
    old = "k1:" + "A" * 43
    new = "k2:" + "B" * 43
    blob = FieldCipher(tuple(parse_keys(old))).encrypt("secret", b"aad")
    rotated = FieldCipher(tuple(parse_keys(f"{new},{old}")))
    assert rotated.decrypt(blob, b"aad") == "secret"  # old values still readable
    assert rotated.encrypt("x", b"a")[2:4] == b"k2"  # new values use the current key
    for bad in ("", "nokey", "k1:short", f"{old},{old}"):
        with pytest.raises(CryptoError):
            parse_keys(bad)


def test_production_refuses_development_encryption_key() -> None:
    base = {
        **get_settings().model_dump(),
        "environment": Environment.PRODUCTION,
        "secret_key": "k" * 40,
        "email_provider": "real",
        "sms_provider": "real",
    }
    with pytest.raises(ConfigurationError, match="DATA_ENCRYPTION_KEYS"):
        create_app(settings=Settings(**base))
