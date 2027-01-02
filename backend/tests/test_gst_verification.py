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
    elsewhere = acx.client.get(
        f"{API}/summary",
        params={"project_id": "00000000-0000-0000-0000-000000000001"},
        headers=accounts,
    )
    assert elsewhere.json()["invoices"] == 0, "another project has no invoice"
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


def test_the_gst_reminder_names_the_projects_to_accounts_but_not_to_the_vendor(acx: Acx) -> None:
    from sqlalchemy import text

    from app.core.db import owner_engine

    b, v, _, accounts = setup(acx)
    with owner_engine().begin() as db:
        first, second = (
            db.scalar(
                text(
                    "INSERT INTO projects (id, org_id, code, name, business_model, status)"
                    " VALUES (gen_random_uuid(), :o, :c, :n, 'epc', 'active') RETURNING id"
                ),
                {"o": b.org_id, "c": code, "n": name},
            )
            for code, name in (("PRJ-07", "Dahej Utilities"), ("PRJ-08", "Vapi Effluent Plant"))
        )

    def missing(no: str, project: object) -> None:
        r = bill(acx, accounts, v, no, invoice=-60, due=10, project_id=str(project))
        assert r.status_code == 201, r.text

    def reminder() -> dict[str, Any]:
        r = acx.client.get(
            "/api/v1/notifications/events", params={"kind": "gst_risk"}, headers=b.admin
        )
        [event] = r.json()
        return dict(event)

    missing("INV-1", first)
    d = (TODAY.replace(day=1)).strftime("%d-%m-%Y")
    upload(acx, accounts, [f"{v.gstin},OTHER,{d},100000,18000,,"])
    assert reminder()["project"] == "PRJ-07 · Dahej Utilities"

    sent = acx.client.post(
        "/api/v1/notifications/events/send", json={"kinds": ["gst_risk"]}, headers=b.admin
    )
    assert sent.status_code == 200, sent.text

    def inbox(h: dict[str, str]) -> str:
        items = acx.client.get("/api/v1/notifications", headers=h).json()["items"]
        return str(next(i["body"] for i in items if "GSTR-2B" in i["body"]))

    assert inbox(accounts).endswith("Project: PRJ-07 · Dahej Utilities")
    assert "PRJ-07" not in inbox(v.h) and "Dahej" not in inbox(v.h)

    missing("INV-2", second)  # one reminder covers the vendor's invoices of both projects
    acx.client.post(f"{API}/reconcile", headers=accounts)
    assert sorted(reminder()["project"].split(", ")) == ["PRJ-07", "PRJ-08"]


def test_vendor_files_proof_and_finance_verifies_it(acx: Acx) -> None:
    """Part 2 (prototype): the Vendor GST compliance tab, "Ask vendor to file / pay GST"
    (the Notification Center's send of the GST reminder), the vendor's ARN upload on its GST
    tab, and Finance verifying it: the month's missing invoices are reconciled and the GST
    hold lifted; a value mismatch is not."""
    import datetime as dt

    b, v, _, accounts = setup(acx)
    three_bills(acx, accounts, v)  # dated 60 days ago
    month = (TODAY - dt.timedelta(days=60)).strftime("%Y-%m")
    d = (TODAY.replace(day=1)).strftime("%d-%m-%Y")
    upload(
        acx,
        accounts,
        [f"{v.gstin},INV-OK,{d},100000,18000,,", f"{v.gstin},INV-DIFF,{d},100000,,8000,8000"],
    )
    got = rows(acx, accounts)
    key = f"gst_risk:{v.org_id}:{TODAY.isoformat()}"
    assert got["INV-MISSING"]["reminder_key"] == key and got["INV-OK"]["reminder_key"] is None

    r = acx.client.get(f"{API}/vendors", headers=accounts)
    assert r.status_code == 200, r.text
    [line] = r.json()
    assert (line["reminder_key"], line["itc_at_risk_paise"], line["invoices"]) == (
        key,
        36_000_00,
        3,
    )
    assert len(line["months"]) == 3
    m = next(x for x in line["months"] if x["return_month"] == month)
    # Some of the month's invoices are in our GSTR-2B: the vendor filed GSTR-1.
    assert (m["gstr1"], m["gstr3b"], m["problems"], m["proof"]) == ("filed", None, 2, None)

    # Ask vendor to file / pay GST: the Notification Center sends the reminder.
    sent = acx.client.post(
        "/api/v1/notifications/events/send", json={"keys": [key]}, headers=b.admin
    )
    assert sent.status_code == 200, sent.text
    assert sent.json()["sent"] + sent.json()["pending_provider"] > 0

    # The vendor's GST tab.
    mine = acx.client.get(f"/api/v1/payables/me/gst/{b.org_id}", headers=v.h)
    assert mine.status_code == 200, mine.text
    assert sorted(x["invoice_no"] for x in mine.json()["invoices_not_reconciled"]) == [
        "INV-DIFF",
        "INV-MISSING",
    ]
    assert "hold_reason" not in mine.json()["invoices_not_reconciled"][0]
    vm = next(x for x in mine.json()["months"] if x["return_month"] == month)
    assert vm["can_upload"] is True

    def submit(**body: Any) -> Any:
        return acx.client.post(
            f"/api/v1/payables/me/gst/{b.org_id}/proofs",
            json={"return_month": month, "arn": "AA2410261234567", **body},
            headers=v.h,
        )

    assert submit(arn="AA-24/10").status_code == 422
    assert submit(return_month="2020-01").status_code == 422  # no invoice that month
    first = submit(arn="aa 2410 2612 34567")
    assert first.status_code == 201, first.text
    assert (first.json()["arn"], first.json()["status"]) == ("AA2410261234567", "submitted")
    assert submit().status_code == 409  # one live proof per month
    assert acx.client.get(f"{API}/summary", headers=accounts).json()["proofs_to_verify"] == 1
    assert acx.client.get(f"{API}/vendors", headers=accounts).json()[0]["proofs_to_verify"] == 1

    # Rights: the vendor cannot verify; only payables.pay holders can.
    pid = first.json()["id"]
    # (a vendor gets 404: the company screen does not exist for it)
    assert acx.client.post(f"{API}/proofs/{pid}/verify", headers=v.h).status_code == 404
    _, pm = acx.member(b, "procurement_manager")
    assert acx.client.post(f"{API}/proofs/{pid}/verify", headers=pm).status_code == 403

    # Rejected with a reason; the vendor uploads another.
    bad = acx.client.post(f"{API}/proofs/{pid}/reject", json={"reason": " "}, headers=accounts)
    assert bad.status_code == 422
    r = acx.client.post(
        f"{API}/proofs/{pid}/reject", json={"reason": "ARN is for another GSTIN"}, headers=accounts
    )
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    second = submit(arn="AA2410269999999")
    assert second.status_code == 201

    r = acx.client.post(f"{API}/proofs/{second.json()['id']}/verify", headers=accounts)
    assert r.status_code == 200, r.text
    assert r.json()["invoices_reconciled"] == ["INV-MISSING"]
    assert (
        acx.client.post(f"{API}/proofs/{second.json()['id']}/verify", headers=accounts).status_code
        == 409
    )
    got = rows(acx, accounts)
    assert (got["INV-MISSING"]["status"], got["INV-MISSING"]["on_hold"]) == (
        "reconciled_manual",
        False,
    )
    assert "AA2410269999999" in got["INV-MISSING"]["manual_note"]
    assert got["INV-DIFF"]["status"] == "value_mismatch"  # a different tax is not fixed by it
    m = next(x for x in acx.client.get(f"{API}/vendors", headers=accounts).json()[0]["months"]
             if x["return_month"] == month)  # fmt: skip
    assert (m["gstr1"], m["gstr3b"], m["proof"]["status"]) == ("filed", "paid", "verified")
    vm = next(
        x
        for x in acx.client.get(f"/api/v1/payables/me/gst/{b.org_id}", headers=v.h).json()["months"]
        if x["return_month"] == month
    )
    assert vm["can_upload"] is False and vm["proof"]["status"] == "verified"
    # Not a company the vendor works with.
    other = acx.buyer()
    assert acx.client.get(f"/api/v1/payables/me/gst/{other.org_id}", headers=v.h).status_code == 404


def test_the_company_picks_its_return_frequency_and_gst_data_provider(acx: Acx) -> None:
    """Founder G1: monthly or quarterly, and the GSP the portal sync will go through."""
    b, _, _, accounts = setup(acx)
    url = f"{API}/settings"
    got = acx.client.get(url, headers=accounts).json()
    assert (got["filing_frequency"], got["gsp_provider"], got["gsp_connected"]) == (
        "monthly",
        None,
        False,
    )
    assert [p["code"] for p in got["providers"]] == [
        "cleartax",
        "masters_india",
        "iris",
        "cygnet",
        "other",
    ]
    _, pm = acx.member(b, "procurement_manager")
    body = {"filing_frequency": "quarterly", "gsp_provider": "cleartax"}
    assert acx.client.put(url, json=body, headers=pm).status_code == 403
    bad = {"filing_frequency": "yearly"}
    assert acx.client.put(url, json=bad, headers=accounts).status_code == 422
    r = acx.client.put(url, json=body, headers=accounts)
    assert r.status_code == 200, r.text
    assert (r.json()["filing_frequency"], r.json()["gsp_provider_name"]) == (
        "quarterly",
        "ClearTax",
    )
    assert acx.client.get(url, headers=pm).json()["filing_frequency"] == "quarterly"
    sync = acx.client.post(f"{API}/sync", headers=accounts)
    assert sync.status_code == 409 and "ClearTax is chosen" in sync.json()["detail"]
    with owner_engine().connect() as conn:
        n = conn.scalar(
            text(
                "SELECT count(*) FROM audit_events WHERE org_id = :o"
                " AND action = 'payables.gst_settings_set'"
            ),
            {"o": b.org_id},
        )
    assert n == 1
