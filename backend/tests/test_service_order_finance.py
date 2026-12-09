"""Service orders part 2: invoice, finance review, payment, retention release, closing."""

from __future__ import annotations

from typing import Any

from tests.access_harness import Acx, Buyer
from tests.test_service_orders import (
    API,
    TODAY,
    approve_all,
    lines_of,
    post,
    released,
    setup,
)
from tests.vendor_helpers import Vendor, add_account, verify_account


def ready_bill(acx: Acx, **over: Any) -> tuple[Buyer, Vendor, dict[str, Any], dict[str, Any], str]:
    """An order with one RA bill approved by the Project Manager, a vendor bank account
    verified by the company, and an Accounts user. 40 sqm x Rs 450 = Rs 18,000 work."""
    b, v, team = setup(acx)
    team["accounts"] = acx.member(b, "accounts_finance")[1]
    rel = acx.client.get(f"{API}/vendors/relationships", headers=b.admin).json()[0]["id"]
    code, acc = add_account(acx, v)
    assert code == 201
    assert verify_account(acx, b.admin, v, rel, acc["id"]) == 200
    o = released(acx, b, v, team, **over)
    acx.client.post(f"{API}/service-orders/me/orders/{o['id']}/acknowledge", headers=v.h)
    r = acx.client.post(
        f"{API}/service-orders/me/orders/{o['id']}/ra-bills",
        json={"bill_date": TODAY, "quantities": {lines_of(o)[0]: "40"}},
        headers=v.h,
    )
    bill = r.json()
    assert post(acx, team["eic"], f"/ra-bills/{bill['id']}/certify").status_code == 200
    assert post(acx, team["pm"], f"/ra-bills/{bill['id']}/approve").status_code == 200
    return b, v, team, o, bill["id"]


def invoice(acx: Acx, v: Vendor, o: dict[str, Any], bill: str, **over: Any) -> Any:
    body = {"invoice_no": "INV/77", "invoice_date": TODAY, "taxable_paise": 1_800_000,
            "gst_paise": 324_000, **over}  # fmt: skip
    return acx.client.post(
        f"{API}/service-orders/me/orders/{o['id']}/ra-bills/{bill}/invoice", json=body, headers=v.h
    )


def ledger(acx: Acx, b: Buyer, v: Vendor) -> dict[str, Any]:
    return dict(acx.client.get(f"{API}/payables/parties/{v.org_id}/ledger", headers=b.admin).json())


def bill_of(acx: Acx, b: Buyer, o: dict[str, Any], bill: str) -> dict[str, Any]:
    view = acx.client.get(f"{API}/service-orders/{o['id']}", headers=b.admin).json()
    return next(x for x in view["bills"] if x["id"] == bill)


def test_from_invoice_to_payment_and_retention_then_the_order_closes(acx: Acx) -> None:
    b, v, team, o, bill = ready_bill(acx)
    acc = team["accounts"]
    r = invoice(acx, v, o, bill)
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["invoiced_by_vendor"]) == ("invoiced", True)
    checks = acx.client.get(f"{API}/service-orders/ra-bills/{bill}/checks", headers=acc).json()
    assert all(c["ok"] for c in checks) and len(checks) == 4

    assert post(acx, acc, f"/ra-bills/{bill}/pay", paid_on=TODAY, mode="neft").status_code == 409
    r = post(acx, acc, f"/ra-bills/{bill}/verify")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "in_finance"
    # Posted to the Party Ledger: gross Rs 21,240 owed, TDS Rs 360 deducted.
    assert [(x["entry_type"], x["credit_paise"], x["debit_paise"]) for x in ledger(acx, b, v)[
        "lines"]] == [("bill", 2_124_000, 0), ("tds", 0, 36_000)]  # fmt: skip
    # Payment approval for the net Rs 19,980 (payment ladder: Super Admin up to Rs 5 lakh).
    approve_all(acx, b, r.json()["finance_request_id"])
    assert bill_of(acx, b, o, bill)["status"] == "cleared"
    r = post(acx, acc, f"/ra-bills/{bill}/pay", paid_on=TODAY, mode="neft", utr="SO-UTR-1")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "paid"
    led = ledger(acx, b, v)
    assert led["lines"][-1]["entry_type"] == "payment"
    assert led["closing_balance_paise"] == 90_000  # the retention, still owed

    # Completed, but not closed while retention is held.
    assert post(acx, team["officer"], f"/{o['id']}/complete").json()["status"] == "completed"
    r = post(acx, acc, f"/{o['id']}/retention/release", paid_on=TODAY, mode="neft")
    assert r.status_code == 409  # not requested
    r = post(acx, acc, f"/{o['id']}/retention/request")
    assert r.status_code == 200 and r.json()["retention_paise"] == 90_000
    early = post(acx, acc, f"/{o['id']}/retention/release", paid_on=TODAY, mode="neft")
    assert early.status_code == 409  # not approved yet
    approve_all(acx, b, r.json()["retention_request_id"])
    r = post(acx, acc, f"/{o['id']}/retention/release", paid_on=TODAY, mode="rtgs", utr="RET-1")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "closed" and r.json()["closed_at"]
    assert ledger(acx, b, v)["closing_balance_paise"] == 0
    # The vendor sees it in its statement, and the payments in the payments list.
    st = acx.client.get(f"{API}/payables/me/statements/{b.org_id}", headers=v.h).json()
    assert [x["entry_type"] for x in st["lines"]] == [
        "bill",
        "tds",
        "payment",
        "retention_released",
    ]
    kinds = [p["kind"] for p in acx.client.get(f"{API}/payables/payments", headers=acc).json()]
    assert sorted(kinds) == ["against_bills", "retention"]


def test_a_failed_check_holds_the_bill_unless_overridden_with_a_comment(acx: Acx) -> None:
    b, v, team, o, bill = ready_bill(acx)
    invoice(acx, v, o, bill, taxable_paise=1_900_000, gst_paise=342_000)  # Rs 1,000 too high
    checks = acx.client.get(f"{API}/service-orders/ra-bills/{bill}/checks", headers=b.admin).json()
    assert [c["ok"] for c in checks] == [False, True, True, True]
    r = post(acx, team["accounts"], f"/ra-bills/{bill}/verify")
    assert r.status_code == 422 and "BR-502" in r.json()["detail"]
    r = post(acx, team["accounts"], f"/ra-bills/{bill}/verify", note="Pay the certified amount")
    assert r.status_code == 200
    assert r.json()["checks_failed"] == ["Invoice taxable value matches the certified bill"]
    # The ledger takes the certified amounts, not the invoice's.
    assert ledger(acx, b, v)["lines"][0]["credit_paise"] == 2_124_000


def test_return_to_vendor_and_finance_rejection_undo_cleanly(acx: Acx) -> None:
    b, v, team, o, bill = ready_bill(acx)
    acc = team["accounts"]
    invoice(acx, v, o, bill)
    assert post(acx, acc, f"/ra-bills/{bill}/return", reason="").status_code == 422
    r = post(acx, acc, f"/ra-bills/{bill}/return", reason="Wrong GSTIN on invoice")
    assert r.status_code == 200
    assert (r.json()["status"], r.json()["invoice_no"]) == ("approved", None)
    assert r.json()["returned_reason"] == "Wrong GSTIN on invoice"
    # A corrected invoice; then finance rejects the payment approval.
    assert invoice(acx, v, o, bill, invoice_no="INV/78").status_code == 200
    req = post(acx, acc, f"/ra-bills/{bill}/verify").json()["finance_request_id"]
    acx.client.post(f"{API}/approvals/{req}/reject", json={"comment": "Hold"}, headers=b.admin)
    assert bill_of(acx, b, o, bill)["status"] == "approved"
    led = ledger(acx, b, v)
    assert [x["entry_type"] for x in led["lines"]] == ["bill", "tds", "reversal", "reversal"]
    assert led["closing_balance_paise"] == 0


def test_an_order_without_retention_closes_when_completed_and_paid(acx: Acx) -> None:
    b, v, team, o, bill = ready_bill(acx, retention_bp=0)
    acc = team["accounts"]
    invoice(acx, v, o, bill)
    req = post(acx, acc, f"/ra-bills/{bill}/verify").json()["finance_request_id"]
    approve_all(acx, b, req)
    bill_of(acx, b, o, bill)
    post(acx, acc, f"/ra-bills/{bill}/pay", paid_on=TODAY, mode="upi")
    assert post(acx, acc, f"/{o['id']}/retention/request").status_code == 409  # not completed
    r = post(acx, team["officer"], f"/{o['id']}/complete")
    assert r.json()["status"] == "closed"


def test_retention_waits_for_every_bill_and_rights_follow_the_role_table(acx: Acx) -> None:
    _, v, team, o, bill = ready_bill(acx)
    assert post(acx, team["officer"], f"/{o['id']}/complete").status_code == 200
    r = post(acx, team["accounts"], f"/{o['id']}/retention/request")
    assert r.status_code == 409 and "every bill" in r.json()["detail"]
    invoice(acx, v, o, bill)
    # Only Accounts (and the Super Admin) review and pay.
    assert post(acx, team["officer"], f"/ra-bills/{bill}/verify").status_code == 403
    assert (
        post(acx, team["pm"], f"/ra-bills/{bill}/pay", paid_on=TODAY, mode="neft").status_code
        == 403
    )
    o2_bill = acx.client.post(
        f"{API}/service-orders/{o['id']}/ra-bills",
        json={"bill_date": TODAY, "quantities": {lines_of(o)[0]: "1"}},
        headers=team["officer"],
    )
    assert o2_bill.status_code == 409  # a completed order takes no more bills


def party(acx: Acx, b: Buyer, v: Vendor) -> dict[str, Any]:
    rows = acx.client.get(f"{API}/payables/parties", headers=b.admin).json()
    return dict(next(x for x in rows if x["vendor_org_id"] == str(v.org_id)))


def test_party_summary_shows_billed_paid_tds_and_retention_held(acx: Acx) -> None:
    """Screen 22, party-wise summary (prototype): Billed, Paid, TDS, Advance, Balance payable
    "incl. retention", and the export with Retention held."""
    b, v, team, o, bill = ready_bill(acx)
    acc = team["accounts"]
    assert invoice(acx, v, o, bill).status_code == 200
    r = post(acx, acc, f"/ra-bills/{bill}/verify")
    p = party(acx, b, v)
    assert (p["billed_paise"], p["paid_paise"], p["tds_paise"]) == (2_124_000, 0, 36_000)
    assert (p["retention_held_paise"], p["payable_paise"]) == (90_000, 2_088_000)
    approve_all(acx, b, r.json()["finance_request_id"])
    post(acx, acc, f"/ra-bills/{bill}/pay", paid_on=TODAY, mode="neft")  # no UTR yet
    p = party(acx, b, v)
    assert (p["paid_paise"], p["payable_paise"], p["retention_held_paise"]) == (
        1_998_000,
        90_000,
        90_000,
    )
    assert p["payments_without_utr"] == 1 and p["last_payment_on"] == TODAY
    s = acx.client.get(f"{API}/payables/summary", headers=acc).json()
    assert (s["tds_paise"], s["retention_held_paise"]) == (36_000, 90_000)
    csv = acx.client.get(f"{API}/payables/parties.csv", headers=acc)
    assert csv.status_code == 200
    head, row = csv.text.splitlines()[:2]
    assert head.startswith("Party,Vendor code,Billed (Rs),Paid (Rs),TDS (Rs),Advance (Rs)")
    assert row.endswith(",21240.00,19980.00,360.00,0.00,900.00,900.00," + TODAY)
    # Released: no longer held, shown as paid.
    assert post(acx, team["officer"], f"/{o['id']}/complete").status_code == 200
    r = post(acx, acc, f"/{o['id']}/retention/request")
    approve_all(acx, b, r.json()["retention_request_id"])
    assert (
        post(acx, acc, f"/{o['id']}/retention/release", paid_on=TODAY, mode="neft", utr="R-2")
    ).status_code == 200
    p = party(acx, b, v)
    assert (p["retention_held_paise"], p["retention_released_paise"]) == (0, 90_000)
    assert (p["paid_paise"], p["payable_paise"]) == (2_088_000, 0)
