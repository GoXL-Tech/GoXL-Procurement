"""Purchase invoices and the three-way match (PO vs GRN vs invoice).

Each test raises a real purchase order (OPC 53 cement, 4000 bags at Rs 400, 18 % GST),
receives 1000 bags of it (1000 accepted), and has an Accounts user and a verified vendor
bank account ready for payment.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

import pytest

from app.platform.relay.public import drain
from tests.access_harness import Acx
from tests.test_receiving import Receiving
from tests.test_receiving_part2 import entitle
from tests.test_service_orders import API, approve_all
from tests.vendor_helpers import add_account, verify_account

INV = f"{API}/invoices"
TODAY = date.today().isoformat()


class Billing:
    """A purchase order with 1000 bags received and accepted, ready to be invoiced."""

    def __init__(self, acx: Acx, received: str = "1000") -> None:
        self.acx = acx
        self.r = Receiving(acx)
        self.b, self.po_id, self.vendor = self.r.b, self.r.po_id, self.r.po.vendor
        entitle(self.b, "invoices.core", "payables.ledger")
        self.accounts = acx.member(self.b, "accounts_finance")[1]
        self.pm = self.r.po.ready.approver  # Project Manager on the project team
        if received:
            challan = self.r.challan("CH-INV-1", received).json()
            g = self.r.grn(challan["id"], qty_received=received)
            assert g.status_code == 201, g.text

    def bank(self) -> None:
        rels = self.acx.client.get(f"{API}/vendors/relationships", headers=self.b.admin).json()
        rel = next(x["id"] for x in rels if str(self.vendor.org_id) in json.dumps(x))
        code, acc = add_account(self.acx, self.vendor)
        assert code == 201, acc
        assert verify_account(self.acx, self.b.admin, self.vendor, rel, acc["id"]) == 200

    def body(
        self, no: str = "INV-SS-1001", qty: str = "500", rate: int = 40_000, **over: Any
    ) -> dict[str, Any]:
        return {
            "invoice_no": no,
            "invoice_date": TODAY,
            "lines": [{"line_ref": 1, "qty": qty, "rate_paise": rate}],
            **over,
        }

    def record(self, h: dict[str, str] | None = None, **over: Any) -> Any:
        return self.acx.client.post(
            f"{INV}/orders/{self.po_id}", json=self.body(**over), headers=h or self.accounts
        )

    def submit_as_vendor(self, **over: Any) -> Any:
        return self.acx.client.post(
            f"{INV}/me/orders/{self.po_id}", json=self.body(**over), headers=self.vendor.h
        )

    def act(self, inv: str, what: str, h: dict[str, str] | None = None, **body: Any) -> Any:
        return self.acx.client.post(f"{INV}/{inv}/{what}", json=body, headers=h or self.accounts)

    def get(self, inv: str, h: dict[str, str] | None = None) -> dict[str, Any]:
        r = self.acx.client.get(f"{INV}/{inv}", headers=h or self.accounts)
        assert r.status_code == 200, r.text
        return dict(r.json())


@pytest.fixture
def bill(acx: Acx) -> Billing:
    return Billing(acx)


def test_vendor_invoice_matches_then_payment_approval_and_utr(acx: Acx, bill: Billing) -> None:
    bill.bank()
    form = acx.client.get(f"{INV}/me/orders/{bill.po_id}", headers=bill.vendor.h)
    assert form.status_code == 200, form.text
    [line] = form.json()["lines"]
    assert (line["po_qty"], line["grn_accepted_qty"], line["suggested_qty"]) == (
        "4000.000",
        "1000.000",
        "1000.000",
    )
    assert form.json()["can_invoice"] is True

    r = bill.submit_as_vendor()
    assert r.status_code == 201, r.text
    inv = r.json()
    # 500 x Rs 400 = Rs 2,00,000 + 18 % GST Rs 36,000 = Rs 2,36,000
    assert (inv["basic_paise"], inv["gst_paise"], inv["total_paise"]) == (
        20_000_000,
        3_600_000,
        23_600_000,
    )
    assert inv["status"] == "submitted" and "match_issues" not in inv  # vendor view
    # due on the invoice date + the order's 45 credit days
    assert inv["due_date"] == (date.today() + timedelta(days=45)).isoformat()

    full = bill.get(inv["id"])
    assert full["by_vendor"] is True and full["match"]["pass"] is True
    assert full["match"]["lines"][0]["checks"] == {
        "qty_within_grn": True,
        "qty_within_po": True,
        "rate_within_tolerance": True,
    }
    summary = acx.client.get(f"{INV}/summary", headers=bill.accounts).json()
    assert (summary["to_action"], summary["mismatch"]) == (1, 0)
    elsewhere = acx.client.get(
        f"{INV}/summary",
        params={"project_id": "00000000-0000-0000-0000-000000000001"},
        headers=bill.accounts,
    )
    assert elsewhere.json()["to_action"] == 0, "another project has no invoice"

    # Not payable before verification and approval.
    early = bill.act(inv["id"], "pay", paid_on=TODAY, mode="neft")
    assert early.status_code == 409
    r = bill.act(inv["id"], "verify")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "verified" and r.json()["payment_request_id"]
    # Posted to the Party Ledger for the total.
    led = acx.client.get(
        f"{API}/payables/parties/{bill.vendor.org_id}/ledger", headers=bill.b.admin
    )
    assert [(x["entry_type"], x["credit_paise"]) for x in led.json()["lines"]] == [
        ("bill", 23_600_000)
    ]
    # In Bills & Payables as a purchase invoice.
    rows = acx.client.get(f"{API}/payables/bills/pending", headers=bill.accounts).json()
    [row] = [x for x in rows if x["ref"] == "INV-SS-1001"]
    assert (row["kind"], row["record_id"]) == ("invoice", inv["id"])

    approve_all(acx, bill.b, r.json()["payment_request_id"])
    drain()
    assert bill.get(inv["id"])["status"] == "approved"
    paid = bill.act(inv["id"], "pay", paid_on=TODAY, mode="neft", utr="UTR-INV-1")
    assert paid.status_code == 200, paid.text
    assert paid.json()["status"] == "paid" and paid.json()["payment_id"]
    led = acx.client.get(
        f"{API}/payables/parties/{bill.vendor.org_id}/ledger", headers=bill.b.admin
    )
    assert led.json()["closing_balance_paise"] == 0

    mine = acx.client.get(f"{INV}/me", headers=bill.vendor.h).json()
    assert [(x["invoice_no"], x["status"]) for x in mine] == [("INV-SS-1001", "paid")]


def test_mismatch_holds_the_invoice_until_overridden_with_a_comment(bill: Billing) -> None:
    # 1200 bags invoiced against 1000 accepted, at Rs 420 (5 % above the PO rate).
    r = bill.record(qty="1200", rate=42_000)
    assert r.status_code == 201, r.text
    inv = r.json()
    assert inv["by_vendor"] is False
    v = bill.act(inv["id"], "verify")
    assert v.status_code == 200, v.text
    assert v.json()["status"] == "mismatch"
    issues = v.json()["match_issues"]
    assert len(issues) == 2
    assert "exceeds GRN-accepted qty 1000" in issues[0] and "differs from PO rate" in issues[1]
    m = bill.get(inv["id"])["match"]
    assert m["pass"] is False and m["lines"][0]["rate_variance_bp"] == "500.00"

    assert bill.act(inv["id"], "pay", paid_on=TODAY, mode="neft").status_code == 409
    # BR-502: the override needs a comment.
    assert bill.act(inv["id"], "override", note=" ").status_code == 422
    o = bill.act(inv["id"], "override", note="Rate revised by email; balance 200 bags on way")
    assert o.status_code == 200, o.text
    assert o.json()["status"] == "verified"
    assert o.json()["override_note"].startswith("Rate revised")
    # Only a mismatch can be overridden.
    assert bill.act(inv["id"], "override", note="again").status_code == 409


def test_a_mismatch_clears_on_a_later_verification_after_more_goods_arrive(
    bill: Billing,
) -> None:
    inv = bill.record(qty="1500").json()
    assert bill.act(inv["id"], "verify").json()["status"] == "mismatch"
    challan = bill.r.challan("CH-INV-2", "600").json()
    assert bill.r.grn(challan["id"], qty_received="600").status_code == 201
    r = bill.act(inv["id"], "verify")
    assert r.status_code == 200 and r.json()["status"] == "verified"


def test_duplicates_and_what_can_be_invoiced(acx: Acx, bill: Billing) -> None:
    assert bill.record(no="INV-77").status_code == 201
    # BR-503: the same number from the same vendor, whatever its case, is refused.
    assert bill.record(no=" inv-77 ").status_code == 409
    # Same date and amount under another number: recorded, but flagged by the match.
    twin = bill.record(no="INV-78").json()
    r = bill.act(twin["id"], "verify")
    assert r.json()["status"] == "mismatch"
    assert any("Possible duplicate of invoice INV-77" in x for x in r.json()["match_issues"])
    # A returned invoice frees its number for the corrected one.
    ret = bill.act(twin["id"], "return", reason="Duplicate of INV-77")
    assert ret.status_code == 200 and ret.json()["status"] == "returned"
    assert bill.act(twin["id"], "verify").status_code == 409

    # Input rules.
    future = (date.today() + timedelta(days=3)).isoformat()
    assert bill.record(no="INV-90", invoice_date=future).status_code == 422
    assert (
        bill.record(no="INV-91", lines=[{"line_ref": 9, "qty": "1", "rate_paise": 1}]).status_code
        == 422
    )
    assert bill.record(no="INV-92", qty="0").status_code == 422


def test_nothing_to_invoice_before_any_goods_are_received(acx: Acx) -> None:
    bill = Billing(acx, received="")
    assert bill.record().status_code == 409
    form = acx.client.get(f"{INV}/orders/{bill.po_id}", headers=bill.accounts).json()
    assert form["can_invoice"] is False


def test_rejected_payment_approval_returns_the_invoice_and_reverses_the_ledger(
    acx: Acx, bill: Billing
) -> None:
    inv = bill.record().json()
    v = bill.act(inv["id"], "verify").json()
    r = acx.client.post(
        f"{API}/approvals/{v['payment_request_id']}/reject",
        json={"comment": "Hold until site confirms"},
        headers=bill.b.admin,
    )
    assert r.status_code == 200, r.text
    drain()
    got = bill.get(inv["id"])
    assert got["status"] == "returned" and "rejected" in got["returned_reason"]
    led = acx.client.get(
        f"{API}/payables/parties/{bill.vendor.org_id}/ledger", headers=bill.b.admin
    )
    assert led.json()["closing_balance_paise"] == 0


def test_who_may_see_and_act(acx: Acx, bill: Billing) -> None:
    inv = bill.record().json()
    # The buyer on the project team sees it; the store in-charge has no invoice tab.
    seen = acx.client.get(INV, headers=bill.pm).json()
    assert [x["invoice_no"] for x in seen] == ["INV-SS-1001"]
    assert acx.client.get(INV, headers=bill.r.incharge).status_code == 403
    # Someone not on the project does not find it at all.
    assert acx.client.get(INV, headers=bill.r.manager).json() == []
    assert acx.client.get(f"{INV}/{inv['id']}", headers=bill.r.manager).status_code == 404
    # Only Accounts verifies or records on the vendor's behalf.
    assert bill.act(inv["id"], "verify", h=bill.pm).status_code == 403
    assert bill.record(h=bill.pm, no="INV-X").status_code == 403
    # Another vendor cannot invoice this order.
    other = bill.r.po.q.vendor_b
    r = acx.client.post(f"{INV}/me/orders/{bill.po_id}", json=bill.body(), headers=other.h)
    assert r.status_code == 404
    # A company user cannot use the vendor's door.
    assert acx.client.get(f"{INV}/me", headers=bill.accounts).status_code == 403


def test_delivered_not_yet_invoiced_in_bills_and_payables(acx: Acx, bill: Billing) -> None:
    """Screen 21, "Delivered, not yet invoiced" (accrued liability) and the undelivered
    commitments under it: 1000 of 4000 bags received, valued at their share of the order
    total (incl. freight and GST), less what the vendor invoiced."""
    po = acx.client.get(f"{API}/purchase-orders/{bill.po_id}", headers=bill.b.admin)
    assert po.status_code == 200, po.text
    total = po.json()["total_paise"]
    project = po.json()["project_id"]

    def box(**q: Any) -> tuple[int, int]:
        r = acx.client.get(f"{API}/payables/bills/summary", params=q, headers=bill.accounts)
        assert r.status_code == 200, r.text
        return r.json()["accrued_liability_paise"], r.json()["undelivered_commitments_paise"]

    assert box() == (round(total / 4), round(total * 3 / 4))
    assert box(project_id=project) == box()
    # Invoiced 500 bags (Rs 2,36,000): only the rest of the delivered value is accrued.
    assert bill.record().status_code == 201
    assert box()[0] == round(total / 4) - 23_600_000
    # Another project's figures do not include this order.
    other = acx.client.get(
        f"{API}/payables/bills/summary",
        params={"project_id": "00000000-0000-0000-0000-000000000001"},
        headers=bill.accounts,
    ).json()
    assert other["accrued_liability_paise"] == 0


# -- the bill file can be opened again (2 Jan 2027) -------------------------------------------

PDF_BILL = ("bill.pdf", b"%PDF-1.4 the vendor's bill", "application/pdf")


def _open(acx: Acx, path: str, h: dict[str, str]) -> Any:
    """Ask for the link, then follow it as the same person."""
    r = acx.client.get(path, headers=h)
    if r.status_code != 200:
        return r
    return acx.client.get(r.json()["url"], headers=h)


def test_the_bill_file_opens_for_who_may_see_the_invoice(acx: Acx, bill: Billing) -> None:
    inv = bill.submit_as_vendor().json()
    assert bill.get(inv["id"])["bill_file"] is None
    assert acx.client.get(f"{INV}/{inv['id']}/file", headers=bill.accounts).status_code == 404
    r = acx.client.post(f"{INV}/{inv['id']}/file", files={"file": PDF_BILL}, headers=bill.accounts)
    assert r.status_code == 200, r.text
    assert bill.get(inv["id"])["bill_file"] == "bill.pdf"

    got = _open(acx, f"{INV}/{inv['id']}/file", bill.accounts)
    assert got.status_code == 200 and got.content == PDF_BILL[1]
    assert _open(acx, f"{INV}/{inv['id']}/file", bill.pm).content == PDF_BILL[1]  # on the project
    # Not on the project: no link; and a link is for one person only.
    assert acx.client.get(f"{INV}/{inv['id']}/file", headers=bill.r.manager).status_code == 404
    link = acx.client.get(f"{INV}/{inv['id']}/file", headers=bill.accounts).json()["url"]
    assert acx.client.get(link, headers=bill.pm).status_code == 404

    # The vendor opens its own bill; another vendor does not find it.
    mine = acx.client.get(f"{INV}/me", headers=bill.vendor.h).json()
    assert mine[0]["document_id"]
    own = _open(acx, f"{INV}/me/{inv['id']}/file", bill.vendor.h)
    assert own.status_code == 200 and own.content == PDF_BILL[1]
    other = bill.r.po.q.vendor_b
    assert acx.client.get(f"{INV}/me/{inv['id']}/file", headers=other.h).status_code == 404
