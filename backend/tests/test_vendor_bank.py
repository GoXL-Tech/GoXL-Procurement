"""Vendor bank accounts (ADR-0016, D15): encrypted at rest, checked by each company for
itself, visible to that company's finance users only once it has approved the vendor;
every full view audited."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.config import ConfigurationError, Environment, Settings, get_settings
from app.core.crypto import CryptoError, FieldCipher, field_cipher, parse_keys
from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind
from app.main import create_app
from app.modules.vendors.public import payment_account
from tests.access_harness import Acx, Buyer
from tests.vendor_helpers import (
    API,
    NUMBER,
    act,
    add_account,
    approved_relationship,
    buyer,
    invite,
    register,
    review_doc,
    staff,
    upload_doc,
    verify_account,
)


def reveal(acx: Acx, h: dict[str, str], rel: str, acc: str, reason: str = "payment run") -> Any:
    return acx.client.post(
        f"{API}/vendors/relationships/{rel}/bank-accounts/{acc}/reveal",
        json={"reason": reason},
        headers=h,
    )


def to_check(acx: Acx, h: dict[str, str], rel: str) -> list[dict[str, Any]]:
    r = acx.client.get(f"{API}/vendors/relationships/{rel}/bank-accounts/check", headers=h)
    assert r.status_code == 200, r.text
    return list(r.json())


def test_account_number_is_encrypted_and_masked(acx: Acx) -> None:
    v = register(acx)
    code, acc = add_account(acx, v)
    assert code == 201, acc
    assert acc["account_number_masked"] == "XXXX7890"
    assert (acc["status"], acc["is_primary"], acc["ifsc"]) == ("active", True, "SBIN0001234")
    assert acc["checks"] == []
    assert "account_number" not in acc and "account_number_enc" not in acc
    with owner_engine().connect() as conn:
        raw = (
            conn.execute(text("SELECT * FROM vendor_bank_accounts WHERE id = :i"), {"i": acc["id"]})
            .mappings()
            .one()
        )
    stored = b" ".join(
        bytes(x) if isinstance(x, bytes | memoryview) else str(x).encode() for x in raw.values()
    )
    assert NUMBER.encode() not in stored  # never stored in clear, not even for the owner role
    assert NUMBER not in str(acx.client.get(f"{API}/vendors/me/bank-accounts", headers=v.h).json())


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
    assert add_account(acx, register(acx), **over)[0] == 422


def test_duplicate_primary_and_deactivate(acx: Acx) -> None:
    v = register(acx)
    _, first = add_account(acx, v)
    assert add_account(acx, v)[0] == 409  # same account twice
    _, second = add_account(acx, v, account_number="99887766554", make_primary=True)
    listed = acx.client.get(f"{API}/vendors/me/bank-accounts", headers=v.h).json()
    accounts = {a["id"]: a for a in listed}
    assert accounts[second["id"]]["is_primary"] and not accounts[first["id"]]["is_primary"]
    path = f"{API}/vendors/me/bank-accounts/{first['id']}"
    assert acx.client.post(f"{path}/make-primary", headers=v.h).status_code == 204
    assert acx.client.post(f"{path}/deactivate", headers=v.h).status_code == 204
    after = {
        a["id"]: a for a in acx.client.get(f"{API}/vendors/me/bank-accounts", headers=v.h).json()
    }
    assert after[first["id"]]["status"] == "inactive" and not after[first["id"]]["is_primary"]
    assert acx.client.post(f"{path}/make-primary", headers=v.h).status_code == 409
    assert add_account(acx, v)[0] == 201  # can be added again, and must be checked again


def test_details_are_immutable_even_in_sql(acx: Acx) -> None:
    v = register(acx)
    _, acc = add_account(acx, v)
    with pytest.raises(DBAPIError, match="cannot be changed"):
        with tenant_session(org_id=v.org_id, org_kind=OrgKind.VENDOR) as db:
            db.execute(
                text("UPDATE vendor_bank_accounts SET ifsc = 'HDFC0000001' WHERE id = :i"),
                {"i": acc["id"]},
            )
    acx.client.post(f"{API}/vendors/me/bank-accounts/{acc['id']}/deactivate", headers=v.h)
    with pytest.raises(DBAPIError, match="cannot be reactivated"):
        with tenant_session(org_id=v.org_id, org_kind=OrgKind.VENDOR) as db:
            db.execute(
                text("UPDATE vendor_bank_accounts SET status = 'active' WHERE id = :i"),
                {"i": acc["id"]},
            )


def test_other_vendor_cannot_touch_account(acx: Acx) -> None:
    v1, v2 = register(acx), register(acx)
    _, acc = add_account(acx, v1)
    r = acx.client.post(f"{API}/vendors/me/bank-accounts/{acc['id']}/deactivate", headers=v2.h)
    assert r.status_code == 404
    assert acx.client.get(f"{API}/vendors/me/bank-accounts", headers=v2.h).json() == []


def test_company_checks_account_with_cheque_and_fraud_signal(acx: Acx) -> None:
    b, v1, rel1 = approved_relationship(acx)
    _, v2, _ = approved_relationship(acx, b)
    unique = f"7{uuid.uuid4().int % 10**11:011d}"
    _, acc = add_account(acx, v1, account_number=unique)
    add_account(acx, v2, account_number=unique)  # same account on another of b's vendors
    outsider = register(acx)
    add_account(acx, outsider, account_number=unique)  # not b's vendor: not counted
    listed = to_check(acx, b.admin, rel1)
    assert [(a["id"], a["decision"], a["cheque_accepted"]) for a in listed] == [
        (acc["id"], None, False)
    ]
    assert listed[0]["used_by_other_vendors"] == 1
    assert unique not in str(listed)
    path = f"vendors/relationships/{rel1}/bank-accounts/{acc['id']}"
    code, body = act(acx, b.admin, f"{path}/verify")
    assert code == 409 and "cancelled cheque" in body["detail"]
    assert act(acx, b.admin, f"{path}/reject")[0] == 409  # reason required
    assert verify_account(acx, b.admin, v1, rel1, acc["id"]) == 200
    assert to_check(acx, b.admin, rel1)[0]["decision"] == "verified"
    mine = acx.client.get(f"{API}/vendors/me/bank-accounts", headers=v1.h).json()
    assert [c["decision"] for c in mine[0]["checks"]] == ["verified"]
    actions = [a for a, _ in acx.audit(b.org_id)]
    assert "vendors.bank_account_verified" in actions
    # Only checkers may check.
    viewer = staff(acx, b, "vendors.view")
    r = acx.client.get(f"{API}/vendors/relationships/{rel1}/bank-accounts/check", headers=viewer)
    assert r.status_code == 403


def test_finance_sees_only_accounts_its_company_verified(acx: Acx) -> None:
    b, v, rel = approved_relationship(acx)
    _, verified = add_account(acx, v)
    _, pending = add_account(acx, v, account_number="55554444333")
    assert verify_account(acx, b.admin, v, rel, verified["id"]) == 200
    fin = acx.member(b, "accounts_finance")[1]
    path = f"{API}/vendors/relationships/{rel}/bank-accounts"
    listed = acx.client.get(path, headers=fin).json()
    assert [a["id"] for a in listed] == [verified["id"]]  # the unchecked account is held back
    assert NUMBER not in str(listed)
    r = reveal(acx, fin, rel, verified["id"])
    assert r.status_code == 200 and r.json()["account_number"] == NUMBER
    assert r.headers["cache-control"] == "no-store"
    assert reveal(acx, fin, rel, pending["id"]).status_code == 404
    assert any(
        a == "vendors.bank_details_viewed" and d["reason"] == "payment run"
        for a, d in acx.audit(b.org_id)
    )
    assert acx.client.get(path, headers=b.admin).status_code == 200  # Super Admin: all rights
    officer = staff(acx, b, "vendors.view")
    assert reveal(acx, officer, rel, verified["id"]).status_code == 403
    assert act(acx, b.admin, f"vendors/relationships/{rel}/suspend", reason="dispute")[0] == 200
    assert acx.client.get(path, headers=fin).json() == []
    assert reveal(acx, fin, rel, verified["id"]).status_code == 404


def test_other_company_check_is_independent(acx: Acx) -> None:
    b1, v, rel1 = approved_relationship(acx)
    _, acc = add_account(acx, v)
    assert verify_account(acx, b1.admin, v, rel1, acc["id"]) == 200
    b2 = buyer(acx)
    invited_only = invite(acx, b2, v)["id"]
    assert to_check(acx, b2.admin, invited_only) == []  # vendor has not accepted b2 yet
    assert act(acx, v.h, f"vendors/me/relationships/{invited_only}/accept")[0] == 200
    listed = to_check(acx, b2.admin, invited_only)
    assert listed[0]["decision"] is None  # b1's verification does not count for b2
    assert listed[0]["cheque_accepted"] is False  # nor does b1's cheque acceptance
    path = f"{API}/vendors/relationships/{rel1}/bank-accounts"
    assert acx.client.get(path, headers=b2.admin).status_code == 404
    with tenant_session(org_id=b2.org_id, org_kind=OrgKind.BUYER) as db:
        assert db.scalar(text("SELECT count(*) FROM vendor_bank_accounts")) == 0
        assert db.scalar(text("SELECT count(*) FROM vendor_bank_account_checks")) == 0


def test_cheque_rules(acx: Acx) -> None:
    b, v, rel = approved_relationship(acx)
    other = register(acx)
    _, acc = add_account(acx, v)
    r = upload_doc(acx, other, "cancelled_cheque", bank_account_id=acc["id"])
    assert r.status_code == 404  # another vendor's account
    cheque = upload_doc(acx, v, "cancelled_cheque", bank_account_id=acc["id"]).json()
    assert review_doc(acx, b.admin, rel, cheque["id"], "reject") == 409  # reason required
    assert review_doc(acx, b.admin, rel, cheque["id"], "reject", "blurred") == 200
    assert verify_account(acx, b.admin, v, rel, acc["id"], cheque=False) == 409
    assert review_doc(acx, b.admin, rel, cheque["id"]) == 200  # a later decision replaces it
    assert verify_account(acx, b.admin, v, rel, acc["id"], cheque=False) == 200
    _, old = add_account(acx, v, account_number="44445555666")
    acx.client.post(f"{API}/vendors/me/bank-accounts/{old['id']}/deactivate", headers=v.h)
    assert upload_doc(acx, v, "cancelled_cheque", bank_account_id=old["id"]).status_code == 409


def test_payment_held_until_this_company_verifies(acx: Acx) -> None:
    b, v, rel = approved_relationship(acx)
    _, acc = add_account(acx, v)

    def pay(company: Buyer) -> Any:
        with tenant_session(
            org_id=company.org_id, org_kind=OrgKind.BUYER, user_id=company.admin_id
        ) as db:
            return payment_account(
                db, company.org_id, v.org_id, actor_user_id=company.admin_id, purpose="payment"
            )

    assert pay(b) is None  # not verified yet: payment held
    assert verify_account(acx, b.admin, v, rel, acc["id"]) == 200
    account = pay(b)
    assert account is not None and account.account_number == NUMBER
    b2, _, _ = approved_relationship(acx)
    assert pay(b2) is None  # not b2's vendor
    # The vendor switches to a new account: payment is held until the company checks it.
    _, new = add_account(acx, v, account_number="11112222333", make_primary=True)
    assert pay(b) is None
    assert verify_account(acx, b.admin, v, rel, new["id"]) == 200
    account = pay(b)
    assert account is not None and account.account_number == "11112222333"
    assert [a for a, _ in acx.audit(b.org_id)].count("vendors.bank_details_used") == 2


def test_ciphertext_bound_to_its_row(acx: Acx) -> None:
    v = register(acx)
    _, a1 = add_account(acx, v)
    _, a2 = add_account(acx, v, account_number="99990000111")
    with owner_engine().connect() as conn:
        enc = conn.scalar(
            text("SELECT account_number_enc FROM vendor_bank_accounts WHERE id = :i"),
            {"i": a1["id"]},
        )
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


def test_vendor_sees_each_company_check(acx: Acx) -> None:
    b, v, rel = approved_relationship(acx)
    _, acc = add_account(acx, v)
    r = upload_doc(acx, v, "cancelled_cheque", bank_account_id=acc["id"])
    assert review_doc(acx, b.admin, rel, r.json()["id"]) == 200
    path = f"vendors/relationships/{rel}/bank-accounts/{acc['id']}/reject"
    assert act(acx, b.admin, path, reason="name mismatch")[0] == 200
    mine = acx.client.get(f"{API}/vendors/me/bank-accounts", headers=v.h).json()
    check = mine[0]["checks"][0]
    assert (check["decision"], check["reason"]) == ("rejected", "name mismatch")
