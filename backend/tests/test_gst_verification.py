"""GST Verification (screen 20), part 1: invoices against GSTR-2B, ITC, holds (BR-504),
manual reconciliation (BR-505)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text

from app.core.db import owner_engine
from tests.access_harness import Acx
from tests.test_bills_payables import TODAY, bill, day
from tests.test_payables import approve_payment, get, post, setup
from tests.vendor_helpers import Vendor

API = "/api/v1/payables/gst"


def rows(acx: Acx, h: dict[str, str], **params: Any) -> dict[str, dict[str, Any]]:
    r = acx.client.get(f"{API}/invoices", params=params, headers=h)
    assert r.status_code == 200, r.text
    return {x["invoice_no"]: x for x in r.json()}


def upload(acx: Acx, h: dict[str, str], lines: list[str], name: str = "2b.csv") -> Any:
    head = (
        "GSTIN of supplier,Invoice number,Invoice date,Taxable value,"
        "Integrated Tax,Central Tax,State/UT Tax"
    )
    data = ("\n".join([head, *lines]) + "\n").encode()
    return acx.client.post(
        f"{API}/gstr2b",
        files={"file": (name, data, "text/csv")},
        data={"period": TODAY.strftime("%Y-%m")},
        headers=h,
    )


def ref(row: dict[str, Any]) -> dict[str, Any]:
    return {k: row[k] for k in ("source_module", "subject_type", "subject_id")}


def three_bills(acx: Acx, h: dict[str, str], v: Vendor) -> None:
    # Rs 1,18,000 each at 18 % -> taxable Rs 1,00,000, GST Rs 18,000.
    for no in ("INV-OK", "INV-DIFF", "INV-MISSING"):
        assert bill(acx, h, v, no, invoice=-60, due=10, amount=118_000_00).status_code == 201


def test_before_any_gstr2b_invoices_are_not_checked_or_awaiting_gstr1(acx: Acx) -> None:
    _, v, _, accounts = setup(acx)
    bill(acx, accounts, v, "OLD", invoice=-60, due=10, amount=118_000_00)
    bill(acx, accounts, v, "NEW", invoice=0, due=30, amount=118_000_00)
    acx.client.post(f"{API}/reconcile", headers=accounts)
    r = rows(acx, accounts)
    assert r["OLD"]["status"] == "not_checked"
    assert r["NEW"]["status"] == "awaiting_gstr1" and "GSTR-1" in r["NEW"]["note"]
    assert (r["OLD"]["taxable_paise"], r["OLD"]["tax_paise"]) == (100_000_00, 18_000_00)


def test_gstr2b_reconciliation_statuses_counts_and_automatic_holds(acx: Acx) -> None:
    _, v, _, accounts = setup(acx)
    three_bills(acx, accounts, v)
    d = (TODAY.replace(day=1)).strftime("%d-%m-%Y")
    r = upload(
        acx,
        accounts,
        [
            f'{v.gstin},INV-OK,{d},"1,00,000.00",18000.00,,',
            f"{v.gstin},inv-diff,{d},100000,,8000,8000",  # Rs 16,000 vs 18,000
            "BAD,INV-X,01-01-2026,1,1,,",  # unreadable GSTIN -> reported
        ],
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["lines"] == 2 and len(body["problems"]) == 1
    assert body["held_now"] == 2  # the company's GST hold rule is on by default
    got = rows(acx, accounts)
    assert got["INV-OK"]["status"] == "matched" and got["INV-OK"]["gstr1_filed"] is True
    assert got["INV-DIFF"]["status"] == "value_mismatch"
    assert got["INV-DIFF"]["tax_in_gstr2b_paise"] == 16_000_00
    assert got["INV-MISSING"]["status"] == "not_in_gstr2b"
    assert got["INV-OK"]["gstr3b_paid"] is None  # needs a GST data provider
    assert got["INV-OK"]["on_hold"] is False and got["INV-DIFF"]["on_hold"] is True
    s = acx.client.get(f"{API}/summary", headers=accounts).json()
    assert (s["itc_eligible_paise"], s["itc_eligible_invoices"]) == (18_000_00, 1)
    assert (s["itc_at_risk_paise"], s["itc_at_risk_invoices"]) == (36_000_00, 2)
    assert (s["vendors_to_chase"], s["payments_on_gst_hold"]) == (1, 2)
    assert s["by_hsn"]["7216"] == {
        "invoices": 3,
        "taxable_paise": 300_000_00,
        "tax_paise": 54_000_00,
        "itc_eligible_paise": 18_000_00,
    }
    assert s["by_vendor"][0]["problems"] == 2
    assert upload(acx, accounts, [f"{v.gstin},INV-OK,{d},100000,18000,,"]).status_code == 201
    again = upload(acx, accounts, [f"{v.gstin},INV-OK,{d},100000,18000,,"])
    assert again.status_code == 409  # the same file twice


def test_a_gst_hold_blocks_payment_approval_and_payment(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    three_bills(acx, accounts, v)
    upload(acx, accounts, [f"{v.gstin},INV-OK,01-01-2026,100000,18000,,"])
    held = rows(acx, accounts)["INV-MISSING"]
    r = post(acx, accounts, f"bills/{held['subject_id']}/request-payment")
    assert r.status_code == 409 and "GST hold" in r.json()["detail"]
    r = acx.client.post(f"{API}/release", json=ref(held), headers=accounts)
    assert r.status_code == 200 and r.json()["on_hold"] is False
    r = post(acx, accounts, f"bills/{held['subject_id']}/request-payment")
    assert r.status_code == 200
    # A hold placed while the payment approval is waiting stops the approval itself.
    r = acx.client.post(
        f"{API}/hold", json={**ref(held), "reason": "Vendor to fix GSTR-1"}, headers=accounts
    )
    assert r.status_code == 200 and r.json()["on_hold"] is True
    approval_id = get(acx, accounts, f"bills/{held['subject_id']}").json()["approval_request_id"]
    approval = acx.client.get(f"/api/v1/approvals/{approval_id}", headers=b.admin).json()
    assert approval["hold_reason"] == "Vendor to fix GSTR-1"
    blocked = acx.client.post(f"/api/v1/approvals/{approval_id}/approve", json={}, headers=b.admin)
    assert blocked.status_code == 409


def test_manual_reconciliation_needs_a_reason_and_releases_the_hold(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    three_bills(acx, accounts, v)
    upload(acx, accounts, [f"{v.gstin},INV-OK,01-01-2026,100000,18000,,"])
    held = rows(acx, accounts)["INV-DIFF"]
    r = acx.client.post(f"{API}/mark-reconciled", json={**ref(held), "note": " "}, headers=accounts)
    assert r.status_code == 422
    r = acx.client.post(
        f"{API}/mark-reconciled",
        json={**ref(held), "note": "ARN AA2711230012345 - amended in GSTR-1"},
        headers=accounts,
    )
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["on_hold"]) == ("reconciled_manual", False)
    assert r.json()["itc_eligible_paise"] == 18_000_00
    # It stays reconciled on the next run, and the history keeps who did it.
    acx.client.post(f"{API}/reconcile", headers=accounts)
    assert rows(acx, accounts)["INV-DIFF"]["status"] == "reconciled_manual"
    log = acx.client.get(
        "/api/v1/history/events",
        params={"action": "payables.gst_reconciled_manually"},
        headers=b.admin,
    ).json()["events"]
    assert log and log[0]["details"]["note"].startswith("ARN")
    # A paid invoice is never put on hold.
    approve_ok = rows(acx, accounts)["INV-OK"]
    req = post(acx, accounts, f"bills/{approve_ok['subject_id']}/request-payment").json()
    approve_payment(acx, b, req)
    post(acx, accounts, f"bills/{approve_ok['subject_id']}/pay", paid_on=day(0), mode="neft")
    r = acx.client.post(f"{API}/hold", json={**ref(approve_ok), "reason": "x"}, headers=accounts)
    assert r.status_code == 409


def test_holds_count_only_while_the_company_rule_is_on(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    three_bills(acx, accounts, v)
    upload(acx, accounts, [f"{v.gstin},INV-OK,01-01-2026,100000,18000,,"])
    # Registration creates the rules row; test companies skip registration.
    with owner_engine().begin() as conn:
        conn.execute(
            text("INSERT INTO organisation_settings (org_id, business_model) VALUES (:o, 'epc')"),
            {"o": b.org_id},
        )
    r = acx.client.patch(
        "/api/v1/organisation/rules", json={"gst_hold_enabled": False}, headers=b.admin
    )
    assert r.status_code == 200, r.text
    assert acx.client.get(f"{API}/summary", headers=accounts).json()["payments_on_gst_hold"] == 0
    missing = rows(acx, accounts)["INV-MISSING"]
    assert post(acx, accounts, f"bills/{missing['subject_id']}/request-payment").status_code == 200


def test_service_order_invoices_are_checked_and_held_too(acx: Acx) -> None:
    from tests.test_service_order_finance import invoice, ready_bill

    b, v, team, o, bill_id = ready_bill(acx)
    invoice(acx, v, o, bill_id)
    got = rows(acx, b.admin)
    service = got["INV/77"]
    assert (service["kind"], service["tax_paise"]) == ("service", 324_000)
    r = acx.client.post(
        f"{API}/hold", json={**ref(service), "reason": "Check SAC"}, headers=b.admin
    )
    assert r.status_code == 200
    r = acx.client.post(
        f"/api/v1/service-orders/ra-bills/{bill_id}/verify", json={}, headers=team["accounts"]
    )
    assert r.status_code == 409 and "GST hold" in r.json()["detail"]


def test_upload_rules_sync_and_rights(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    bad = acx.client.post(
        f"{API}/gstr2b",
        files={"file": ("x.csv", b"Date,Amount\n1,2\n", "text/csv")},
        headers=accounts,
    )
    assert bad.status_code == 422
    r = acx.client.post(f"{API}/sync", headers=accounts)
    assert r.status_code == 409 and "GSP" in r.json()["detail"]
    _, pm = acx.member(b, "procurement_manager")
    assert acx.client.get(f"{API}/summary", headers=pm).status_code == 200
    assert upload(acx, pm, [f"{v.gstin},A,01-01-2026,1,1,,"]).status_code == 403
    _, officer = acx.member(b, "procurement_officer")
    assert acx.client.get(f"{API}/summary", headers=officer).status_code == 403


def test_unpaid_invoices_missing_from_gstr2b_remind_the_vendor_and_accounts(acx: Acx) -> None:
    import datetime as dt

    from app.core.db import tenant_session
    from app.core.principal import OrgKind
    from app.modules.payables.gst import _reminders
    from app.platform.notifications.public import ScanContext

    b, v, _, accounts = setup(acx)
    three_bills(acx, accounts, v)
    bill(acx, accounts, v, "INV-NEW", invoice=0, due=30, amount=118_000_00)  # GSTR-1 not due
    d = (TODAY.replace(day=1)).strftime("%d-%m-%Y")
    upload(
        acx,
        accounts,
        [f"{v.gstin},INV-OK,{d},100000,18000,,", f"{v.gstin},INV-DIFF,{d},100000,,8000,8000"],
    )

    def scan(today: dt.date) -> list[Any]:
        ctx = ScanContext(org_id=b.org_id, today=today, lead_days={}, kinds=frozenset({"gst_risk"}))
        with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER) as db:
            return list(_reminders(db, ctx))

    [e] = scan(TODAY)
    # One per vendor: the mismatch and the missing invoice; not the matched one, not the
    # one still inside the vendor's GSTR-1 window.
    assert e.kind == "gst_risk" and e.title.startswith("GST filing issue - ")
    assert "2 of your invoices" in e.message and "INV-NEW" not in e.message
    assert "Rs 36,000.00" in e.message  # ITC at risk: 2 x Rs 18,000
    assert {(r.kind, r.id) for r in e.recipients} == {
        ("vendor", str(v.org_id)),
        ("role", "accounts_finance"),
    }
    assert (e.priority, e.channels) == ("medium", ("email", "inapp"))
    # Nothing when the company has switched GST risk reminders off.
    ctx = ScanContext(org_id=b.org_id, today=TODAY, lead_days={}, kinds=frozenset())
    with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER) as db:
        assert list(_reminders(db, ctx)) == []
    upcoming = acx.client.get(
        "/api/v1/notifications/events", params={"kind": "gst_risk"}, headers=b.admin
    )
    assert upcoming.status_code == 200, upcoming.text
    assert [x["kind"] for x in upcoming.json()] == ["gst_risk"]
