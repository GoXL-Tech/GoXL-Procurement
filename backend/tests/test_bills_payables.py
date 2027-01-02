"""Bills & Payables (journey PDF screen 21; prototype): legacy bills, pending bills from the
suite, the screen's figures, paying bills, importing them and payment reminders."""

from __future__ import annotations

import datetime as dt
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind
from app.modules.payables.bills import _reminders
from app.platform.notifications.public import ScanContext
from tests.access_harness import Acx, Buyer
from tests.test_payables import approve_payment, get, post, setup
from tests.vendor_helpers import Vendor

TODAY = dt.datetime.now(ZoneInfo("Asia/Kolkata")).date()
LAKH = 100_000 * 100


def day(n: int) -> str:
    return (TODAY + dt.timedelta(days=n)).isoformat()


def bill(
    acx: Acx,
    h: dict[str, str],
    v: Vendor,
    no: str,
    *,
    invoice: int,
    due: int,
    amount: int = LAKH,
    **over: Any,
) -> Any:
    return post(
        acx,
        h,
        "bills",
        vendor_org_id=str(v.org_id),
        invoice_no=no,
        invoice_date=day(invoice),
        due_date=day(due),
        amount_paise=amount,
        description="Structural steel - Zone 1",
        **{"hsn_sac": "7216", **over},
    )


def test_a_legacy_bill_is_owed_in_the_ledger_and_listed_as_pending(acx: Acx) -> None:
    _, v, _, accounts = setup(acx)
    r = bill(acx, accounts, v, "INV-AB-1042", invoice=-60, due=-15)
    assert r.status_code == 201, r.text
    assert (r.json()["status"], r.json()["source"]) == ("pending", "entered")
    led = get(acx, accounts, f"parties/{v.org_id}/ledger").json()
    assert [(x["entry_type"], x["credit_paise"], x["reference"]) for x in led["lines"]] == [
        ("bill", LAKH, "INV-AB-1042")
    ]
    rows = get(acx, accounts, "bills/pending").json()
    assert [(x["ref"], x["kind"], x["days_overdue"]) for x in rows] == [
        ("INV-AB-1042", "legacy", 15)
    ]
    assert rows[0]["record_id"] == r.json()["id"], "a screen can open the bill from this list"
    # Credit days instead of a due date (default 30).
    r = post(
        acx,
        accounts,
        "bills",
        vendor_org_id=str(v.org_id),
        invoice_no="INV-2",
        invoice_date=day(-1),
        amount_paise=LAKH,
        description="Cement",
        credit_days=45,
    )
    assert r.json()["due_date"] == day(44)


def test_bill_rules(acx: Acx) -> None:
    _, v, _, accounts = setup(acx)
    assert bill(acx, accounts, v, "X-1", invoice=-5, due=10).status_code == 201
    assert bill(acx, accounts, v, "x-1", invoice=-5, due=10).status_code == 409  # same invoice
    assert bill(acx, accounts, v, "X-2", invoice=2, due=10).status_code == 422  # future
    assert bill(acx, accounts, v, "X-3", invoice=-5, due=-6).status_code == 422  # due < invoice
    assert bill(acx, accounts, v, "X-4", invoice=-5, due=5, hsn_sac="12AB").status_code == 422


def test_the_screens_figures_ageing_project_and_vendor_totals(acx: Acx) -> None:
    _, v, _, accounts = setup(acx)
    bill(acx, accounts, v, "OVER-70", invoice=-100, due=-70, amount=4 * LAKH)
    bill(acx, accounts, v, "OVER-40", invoice=-60, due=-40, amount=3 * LAKH)
    bill(acx, accounts, v, "OVER-10", invoice=-40, due=-10, amount=2 * LAKH)
    bill(acx, accounts, v, "SOON-3", invoice=-27, due=3, amount=LAKH)
    bill(acx, accounts, v, "LATER", invoice=-1, due=40, amount=LAKH // 2)
    s = get(acx, accounts, "bills/summary").json()
    assert (s["total_pending_paise"], s["pending_bills"]) == (int(10.5 * LAKH), 5)
    assert (s["overdue_paise"], s["overdue_bills"]) == (9 * LAKH, 3)
    assert (s["due_7_days_paise"], s["due_7_days_bills"]) == (LAKH, 1)
    assert s["ageing_paise"] == {
        "not_yet_due": int(1.5 * LAKH),
        "1_30_days_late": 2 * LAKH,
        "31_60_days_late": 3 * LAKH,
        "over_60_days_late": 4 * LAKH,
    }
    # No purchase orders in this company: nothing delivered and not invoiced.
    assert (s["accrued_liability_paise"], s["undelivered_commitments_paise"]) == (0, 0)
    assert s["by_vendor"][0]["share_pct"] == 100.0
    assert s["by_project"]["none"]["overdue_paise"] == 9 * LAKH
    rows = get(acx, accounts, "bills/pending").json()
    assert [x["ref"] for x in rows] == ["OVER-70", "OVER-40", "OVER-10", "SOON-3", "LATER"]


def test_paying_a_bill_needs_payment_approval_then_accounts_pays(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    one = bill(acx, accounts, v, "PAY-1", invoice=-20, due=10).json()
    assert (
        post(acx, accounts, f"bills/{one['id']}/pay", paid_on=day(0), mode="neft").status_code
        == 409
    )
    r = post(acx, accounts, f"bills/{one['id']}/request-payment")
    assert r.status_code == 200 and r.json()["status"] == "awaiting_approval"
    approve_payment(acx, b, r.json())
    r = post(acx, accounts, f"bills/{one['id']}/pay", paid_on=day(0), mode="rtgs", utr="BILLUTR1")
    assert r.status_code == 200 and r.json()["status"] == "paid"
    assert get(acx, accounts, "bills/pending").json() == []
    assert get(acx, accounts, f"parties/{v.org_id}/ledger").json()["closing_balance_paise"] == 0


def test_cancelling_a_bill_reverses_it(acx: Acx) -> None:
    _, v, _, accounts = setup(acx)
    one = bill(acx, accounts, v, "DUP-1", invoice=-3, due=20).json()
    assert post(acx, accounts, f"bills/{one['id']}/cancel", reason="").status_code == 422
    r = post(acx, accounts, f"bills/{one['id']}/cancel", reason="Entered twice")
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    led = get(acx, accounts, f"parties/{v.org_id}/ledger").json()
    assert [x["entry_type"] for x in led["lines"]] == ["bill", "reversal"]
    # The number can be used again once the wrong one is cancelled.
    assert bill(acx, accounts, v, "DUP-1", invoice=-3, due=20).status_code == 201


def upload(acx: Acx, h: dict[str, str], rows: list[str], confirm: bool) -> Any:
    data = (
        "\n".join(["Invoice No,Vendor GSTIN,Invoice Date,Amount,Credit Days,Description", *rows])
        + "\n"
    ).encode()
    return acx.client.post(
        "/api/v1/payables/bills/import",
        files={"file": ("bills.csv", data, "text/csv")},
        data={"confirm": "true" if confirm else "false"},
        headers=h,
    )


def test_importing_legacy_bills_all_or_nothing(acx: Acx) -> None:
    _, v, _, accounts = setup(acx)
    d = TODAY - dt.timedelta(days=20)
    good = [
        f'IMP-1,{v.gstin},{d:%d/%m/%Y},"1,25,000.00",30,Cement',
        f"IMP-2,{v.gstin.lower()},{d:%Y-%m-%d},50000,,TMT bars",
    ]
    preview = upload(acx, accounts, good, confirm=False).json()
    assert (preview["ready"], preview["saved"], preview["problems"]) == (2, False, [])
    assert preview["total_paise"] == 12_500_000 + 5_000_000
    assert get(acx, accounts, "bills/pending").json() == []  # a preview saves nothing
    bad = [*good, f"IMP-3,27AAAAA0000A1Z5,{d:%Y-%m-%d},100,30,x"]
    r = upload(acx, accounts, bad, confirm=True).json()
    assert r["saved"] is False and "no vendor of your company" in r["problems"][0]
    r = upload(acx, accounts, good, confirm=True).json()
    assert r["saved"] is True
    rows = get(acx, accounts, "bills/pending").json()
    assert sorted(x["ref"] for x in rows) == ["IMP-1", "IMP-2"]


def test_service_order_bills_are_listed_with_their_due_dates(acx: Acx) -> None:
    from tests.test_service_order_finance import ready_bill

    b, _, _, o, _ = ready_bill(acx)
    rows = acx.client.get("/api/v1/payables/bills/pending", headers=b.admin).json()
    service = [x for x in rows if x["kind"] == "service"]
    assert len(service) == 1
    assert service[0]["order_ref"] == o["order_no"]
    assert service[0]["record_id"] == o["id"]
    assert service[0]["amount_paise"] == 1_998_000  # the net payable of the RA bill
    assert service[0]["due_date"] == day(30)  # bill date + the order's 30 payment days


def scan(b: Buyer, today: dt.date) -> list[Any]:
    ctx = ScanContext(
        org_id=b.org_id,
        today=today,
        lead_days={"bill": 5},
        kinds=frozenset({"bill_due", "bill_overdue"}),
    )
    with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER) as db:
        return list(_reminders(db, ctx))


def test_payment_reminders_go_to_accounts_and_procurement(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    bill(acx, accounts, v, "LATE", invoice=-30, due=-2)
    bill(acx, accounts, v, "VERY", invoice=-70, due=-31)
    bill(acx, accounts, v, "SOON", invoice=-25, due=3)
    bill(acx, accounts, v, "FAR", invoice=-1, due=40)
    events = {e.reference: e for e in scan(b, TODAY)}
    assert set(events) == {"LATE", "VERY", "SOON"}
    assert (events["LATE"].kind, events["LATE"].priority) == ("bill_overdue", "medium")
    # Only a bill more than 30 days late is high priority.
    assert (events["VERY"].kind, events["VERY"].priority) == ("bill_overdue", "high")
    assert (events["SOON"].kind, events["SOON"].priority) == ("bill_due", "low")
    assert events["LATE"].title.startswith("Overdue bill LATE - ₹")
    assert events["LATE"].link_path.startswith("/payables/")
    assert {r.id for r in events["LATE"].recipients} == {"accounts_finance", "procurement_manager"}
    # "Send payment reminders" on the screen = the Notification Center's send, bill kinds only.
    r = acx.client.post(
        "/api/v1/notifications/events/send",
        json={"kinds": ["bill_due", "bill_overdue"]},
        headers=accounts,
    )
    assert r.status_code == 200, r.text
    inbox = acx.client.get("/api/v1/notifications", headers=accounts).json()["items"]
    assert any("overdue" in i["title"].lower() for i in inbox)


def test_payment_reminders_name_the_project(acx: Acx) -> None:
    b, v, _, accounts = setup(acx)
    with owner_engine().begin() as db:
        project = db.scalar(
            text(
                "INSERT INTO projects (id, org_id, code, name, business_model, status)"
                " VALUES (gen_random_uuid(), :o, 'PRJ-07', 'Dahej Utilities', 'epc', 'active')"
                " RETURNING id"
            ),
            {"o": b.org_id},
        )
    r = bill(acx, accounts, v, "LATE", invoice=-30, due=-2, project_id=str(project))
    assert r.status_code == 201, r.text
    bill(acx, accounts, v, "NONE", invoice=-30, due=-2)  # a bill of no project
    events = {e.reference: e.project for e in scan(b, TODAY)}
    assert events == {"LATE": "PRJ-07 · Dahej Utilities", "NONE": None}
    shown = acx.client.get("/api/v1/notifications/events", headers=b.admin).text
    assert "Dahej Utilities" in shown and str(project) not in shown

    send = acx.client.post(
        "/api/v1/notifications/events/send", json={"kinds": ["bill_overdue"]}, headers=accounts
    )
    assert send.status_code == 200, send.text
    inbox = acx.client.get("/api/v1/notifications", headers=accounts).json()["items"]
    late = next(i for i in inbox if "LATE" in i["body"])
    none = next(i for i in inbox if "NONE" in i["body"])
    assert late["body"].endswith("Project: PRJ-07 · Dahej Utilities")
    assert "Project" not in none["body"]
    with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER) as db:
        kept = db.scalars(text("SELECT DISTINCT project FROM notification_deliveries")).all()
    assert set(kept) == {"PRJ-07 · Dahej Utilities", None}


def test_rights(acx: Acx) -> None:
    b, v, _, _ = setup(acx)
    _, officer = acx.member(b, "procurement_officer")
    assert get(acx, officer, "bills/summary").status_code == 200
    assert bill(acx, officer, v, "NO", invoice=-1, due=5).status_code == 403
    _, store = acx.member(b, "store_manager")
    assert get(acx, store, "bills/pending").status_code == 403
