"""Party Ledger and Payments, part 1 (screen 22; BR-506..510; ADR-0008)."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import date, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import owner_engine
from tests.access_harness import Acx, Buyer
from tests.vendor_helpers import (
    API,
    Vendor,
    add_account,
    approved_relationship,
    register,
    verify_account,
)

LAKH = 100_000 * 100  # paise
TODAY = date.today()


def licence(b: Buyer) -> None:
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO organisation_entitlements (org_id, capability_id, source)"
                " VALUES (:o, 'payables.ledger', 'test')"
            ),
            {"o": b.org_id},
        )


def setup(acx: Acx, *, verified: bool = True) -> tuple[Buyer, Vendor, str, dict[str, str]]:
    """A company with an approved vendor (bank account verified by this company) and an
    Accounts user."""
    b, v, rel = approved_relationship(acx)
    licence(b)
    if verified:
        code, acc = add_account(acx, v)
        assert code == 201, acc
        assert verify_account(acx, b.admin, v, rel, acc["id"]) == 200
    _, accounts = acx.member(b, "accounts_finance")
    return b, v, rel, accounts


def post(acx: Acx, h: dict[str, str], path: str, **body: Any) -> Any:
    return acx.client.post(f"{API}/payables/{path}", json=body, headers=h)


def get(acx: Acx, h: dict[str, str], path: str, **params: Any) -> Any:
    return acx.client.get(f"{API}/payables/{path}", params=params, headers=h)


def approve_payment(acx: Acx, b: Buyer, payment: dict[str, Any]) -> None:
    rid = payment["approval_request_id"]
    while True:
        r = acx.client.get(f"{API}/approvals/{rid}", headers=b.admin).json()
        if r["status"] == "approved":
            return
        assert (
            acx.client.post(f"{API}/approvals/{rid}/approve", json={}, headers=b.admin).status_code
            == 200
        )


def paid(acx: Acx, b: Buyer, v: Vendor, h: dict[str, str], rupees: int, **release: Any) -> Any:
    r = post(acx, h, "payments", vendor_org_id=str(v.org_id), amount_paise=rupees * 100)
    assert r.status_code == 201, r.text
    approve_payment(acx, b, r.json())
    body = {"paid_on": TODAY.isoformat(), "mode": "neft", **release}
    return post(acx, h, f"payments/{r.json()['id']}/release", **body)


# -- payments --------------------------------------------------------------------------------


def test_advance_payment_goes_through_approval_then_accounts_releases_it(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    r = post(acx, accounts, "payments", vendor_org_id=str(v.org_id), amount_paise=2 * LAKH,
             purpose="Mobilisation advance")  # fmt: skip
    assert r.status_code == 201, r.text
    pay = r.json()
    assert pay["status"] == "awaiting_approval" and pay["kind"] == "on_account"
    # Payment ladder default: up to Rs 5 lakh -> Super Admin.
    approval = acx.client.get(f"{API}/approvals/{pay['approval_request_id']}", headers=b.admin)
    assert [s["role"] for s in approval.json()["steps"]] == ["super_admin"]

    early = post(acx, accounts, f"payments/{pay['id']}/release", paid_on=TODAY.isoformat(),
                 mode="neft")  # fmt: skip
    assert early.status_code == 409  # not approved yet
    approve_payment(acx, b, pay)
    assert get(acx, accounts, f"payments/{pay['id']}").json()["status"] == "approved"

    r = post(acx, accounts, f"payments/{pay['id']}/release", paid_on=TODAY.isoformat(),
             mode="rtgs", utr="SBIN12345678")  # fmt: skip
    assert r.status_code == 200, r.text
    done = r.json()
    assert done["status"] == "released" and done["mode_name"] == "RTGS"
    assert done["utr"] == "SBIN12345678" and done["account_last4"] == "7890"
    assert done["missing_utr"] is False

    led = get(acx, accounts, f"parties/{v.org_id}/ledger").json()
    assert [(x["entry_type"], x["debit_paise"]) for x in led["lines"]] == [
        ("advance_payment", 2 * LAKH)
    ]
    assert led["closing_balance_paise"] == -2 * LAKH  # an advance with the vendor
    assert "a/c ending 7890" in led["lines"][0]["particulars"]


def test_no_payment_without_a_bank_account_verified_by_this_company(acx: Acx) -> None:
    b, v, _, accounts = setup(acx, verified=False)
    r = paid(acx, b, v, accounts, 50_000)
    assert r.status_code == 409 and "verified" in r.json()["detail"]


def test_only_approved_vendors_can_be_paid(acx: Acx) -> None:
    b, v, rel, accounts = setup(acx)
    assert acx.client.post(f"{API}/vendors/relationships/{rel}/suspend", json={"reason": "x"},
                           headers=b.admin).status_code == 200  # fmt: skip
    r = post(acx, accounts, "payments", vendor_org_id=str(v.org_id), amount_paise=LAKH)
    assert r.status_code == 409


def test_utr_can_be_added_later_and_is_used_once(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    first = paid(acx, b, v, accounts, 10_000).json()
    assert first["missing_utr"] is True
    s = get(acx, accounts, "summary").json()
    assert s["payments_without_utr"] == 1
    assert [p["id"] for p in get(acx, accounts, "payments", without_utr=True).json()] == [
        first["id"]
    ]
    r = post(acx, accounts, f"payments/{first['id']}/utr", utr="HDFC0001")
    assert r.status_code == 200 and r.json()["missing_utr"] is False
    second = paid(acx, b, v, accounts, 5_000, utr="hdfc0001")  # same UTR, any case
    assert second.status_code == 409


def test_rejected_and_cancelled_payments_never_reach_the_ledger(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    r = post(acx, accounts, "payments", vendor_org_id=str(v.org_id), amount_paise=LAKH)
    pay = r.json()
    rid = pay["approval_request_id"]
    acx.client.post(f"{API}/approvals/{rid}/reject", json={"comment": "No"}, headers=b.admin)
    assert get(acx, accounts, f"payments/{pay['id']}").json()["status"] == "rejected"
    assert post(acx, accounts, f"payments/{pay['id']}/release", paid_on=TODAY.isoformat(),
                mode="neft").status_code == 409  # fmt: skip

    other = post(acx, accounts, "payments", vendor_org_id=str(v.org_id), amount_paise=LAKH).json()
    r = post(acx, accounts, f"payments/{other['id']}/cancel", reason="Duplicate")
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    approval = acx.client.get(f"{API}/approvals/{other['approval_request_id']}", headers=b.admin)
    assert approval.json()["status"] == "withdrawn"
    assert get(acx, accounts, f"parties/{v.org_id}/ledger").json()["lines"] == []


def test_a_bounced_payment_is_reversed_not_deleted(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    pay = paid(acx, b, v, accounts, 30_000, mode="cheque", utr="CHQ000123").json()
    assert post(acx, accounts, f"payments/{pay['id']}/reverse", reason="").status_code == 422
    r = post(acx, accounts, f"payments/{pay['id']}/reverse", reason="Cheque bounced")
    assert r.status_code == 200 and r.json()["status"] == "reversed"
    led = get(acx, accounts, f"parties/{v.org_id}/ledger").json()
    assert [x["entry_type"] for x in led["lines"]] == ["advance_payment", "reversal"]
    assert led["closing_balance_paise"] == 0
    assert post(acx, accounts, f"payments/{pay['id']}/reverse", reason="again").status_code == 409


# -- opening balances and the ledger -----------------------------------------------------------


def test_opening_balance_once_per_vendor_and_corrected_by_reversal(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    start = (TODAY - timedelta(days=30)).isoformat()
    r = post(acx, accounts, "opening-balances", vendor_org_id=str(v.org_id),
             amount_paise=5 * LAKH, direction="we_owe", as_on=start)  # fmt: skip
    assert r.status_code == 201, r.text
    again = post(acx, accounts, "opening-balances", vendor_org_id=str(v.org_id),
                 amount_paise=LAKH, direction="we_owe", as_on=start)  # fmt: skip
    assert again.status_code == 409
    future = post(acx, accounts, "opening-balances", vendor_org_id=str(v.org_id),
                  amount_paise=LAKH, direction="we_owe",
                  as_on=(TODAY + timedelta(days=1)).isoformat())  # fmt: skip
    assert future.status_code == 422

    entry = r.json()["entry_id"]
    assert post(acx, accounts, f"entries/{entry}/reverse", reason="Wrong amount").status_code == 201
    assert post(acx, accounts, f"entries/{entry}/reverse", reason="again").status_code == 409
    r = post(acx, accounts, "opening-balances", vendor_org_id=str(v.org_id),
             amount_paise=4 * LAKH, direction="we_owe", as_on=start)  # fmt: skip
    assert r.status_code == 201

    paid(acx, b, v, accounts, 100_000, utr="UTR-OB-1")
    led = get(acx, accounts, f"parties/{v.org_id}/ledger").json()
    assert [(x["entry_type"], x["balance_paise"]) for x in led["lines"]] == [
        ("opening_balance", 5 * LAKH),
        ("opening_balance", 9 * LAKH),  # the new line has the same "as on" date
        ("reversal", 4 * LAKH),  # the correction is dated today
        ("advance_payment", 3 * LAKH),
    ]
    later = get(acx, accounts, f"parties/{v.org_id}/ledger", date_from=TODAY.isoformat()).json()
    assert later["brought_forward_paise"] == 9 * LAKH
    assert later["closing_balance_paise"] == 3 * LAKH

    parties = get(acx, accounts, "parties").json()
    assert parties == [
        {
            "vendor_org_id": str(v.org_id),
            "vendor_name": parties[0]["vendor_name"],
            "vendor_code": None,
            "relationship_status": "approved",
            "vendor_type": "stockist",
            "gstin": parties[0]["gstin"],
            "pan": parties[0]["gstin"][2:12],
            "last_paid_to": parties[0]["last_paid_to"],
            "credits_paise": 9 * LAKH,
            "debits_paise": 6 * LAKH,
            # Live entries only: the reversed entry and its reversal are left out.
            "billed_paise": 4 * LAKH,
            "paid_paise": 1 * LAKH,
            "tds_paise": 0,
            "advance_payments_paise": 1 * LAKH,
            "retention_released_paise": 0,
            "retention_held_paise": 0,
            "payable_paise": 3 * LAKH,
            "advance_paise": 0,
            "last_payment_on": TODAY.isoformat(),
            "payments_without_utr": 0,
        }
    ]
    s = get(acx, accounts, "summary").json()
    assert (s["total_payable_paise"], s["advances_paise"], s["payments_recorded"]) == (
        3 * LAKH,
        0,
        1,
    )


def test_ledger_export_is_a_safe_spreadsheet(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    paid(acx, b, v, accounts, 1_000, utr="=HYPERLINK")
    r = get(acx, accounts, f"parties/{v.org_id}/ledger.csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0][0] == "Date" and rows[1][2] == "'=HYPERLINK"
    assert rows[1][4] == "1000.00" and rows[1][6] == "-1000.00"


def test_ledger_lines_cannot_be_changed_even_in_sql(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    paid(acx, b, v, accounts, 1_000)
    for sql in (
        "UPDATE ledger_entries SET debit_paise = 1 WHERE vendor_org_id = :v",
        "DELETE FROM ledger_entries WHERE vendor_org_id = :v",
    ):
        with pytest.raises(DBAPIError), owner_engine().begin() as conn:
            conn.execute(text(sql), {"v": v.org_id})


# -- rights and privacy ----------------------------------------------------------------------


def test_default_rights_follow_the_role_table(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    for role in ("procurement_manager", "procurement_officer", "ceo"):
        _, h = acx.member(b, role)
        assert get(acx, h, "parties").status_code == 200
        r = post(acx, h, "payments", vendor_org_id=str(v.org_id), amount_paise=LAKH)
        assert r.status_code == 403  # only Accounts (and the Super Admin) pay
    _, store = acx.member(b, "store_manager")
    assert get(acx, store, "parties").status_code == 403
    assert get(acx, accounts, "parties").status_code == 200


def test_unlicensed_company_does_not_see_the_module(acx: Acx) -> None:
    b, _, _ = approved_relationship(acx)
    assert get(acx, b.admin, "summary").status_code == 404


def test_companies_never_see_each_others_ledgers(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    paid(acx, b, v, accounts, 1_000)
    other, _, _ = approved_relationship(acx)
    licence(other)
    assert get(acx, other.admin, "parties").json() == []
    assert get(acx, other.admin, f"parties/{v.org_id}/ledger").status_code == 404


def test_the_vendor_sees_its_own_statement(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    post(acx, accounts, "opening-balances", vendor_org_id=str(v.org_id), amount_paise=LAKH,
         direction="we_owe", as_on=TODAY.isoformat(), note="internal note")  # fmt: skip
    paid(acx, b, v, accounts, 40_000, utr="UTR-V-1")
    companies = get(acx, v.h, "me/statements").json()
    assert len(companies) == 1
    assert companies[0]["company_org_id"] == str(b.org_id)
    assert companies[0]["due_to_you_paise"] == 60_000 * 100
    st = get(acx, v.h, f"me/statements/{b.org_id}").json()
    assert [x["entry_type"] for x in st["lines"]] == ["opening_balance", "advance_payment"]
    assert st["lines"][1]["reference"] == "UTR-V-1"
    assert "note" not in st["lines"][0] and "project_id" not in st["lines"][0]
    assert get(acx, v.h, f"me/statements/{uuid.uuid4()}").status_code == 404
    # Another vendor sees nothing of it; company users cannot use the vendor endpoints.
    other = register(acx)
    assert get(acx, other.h, "me/statements").json() == []
    assert get(acx, other.h, f"me/statements/{b.org_id}").status_code == 404
    assert get(acx, accounts, "me/statements").status_code == 403
