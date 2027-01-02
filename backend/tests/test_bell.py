"""The bell: what waits for each designation now, and where each line leads."""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import text

from app.core.db import owner_engine
from tests.access_harness import Acx
from tests.test_missing_links import events, send
from tests.test_purchase_links import Bought, Yard


def bell(b: Bought, h: dict[str, str], query: str = "") -> dict[str, Any]:
    found = b.call("GET", f"analytics/bell{query}", h, ok=200)
    assert found["count"] == len(found["items"])
    return dict(found)


def lines(found: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    return [i for i in found["items"] if i["kind"] == kind]


def test_an_approval_leaves_the_bell_once_it_is_decided(acx: Acx) -> None:
    b = Bought(acx, approve=False)
    assert lines(bell(b, b.r.buyer.admin), "approvals") == []  # nobody decides their own
    admin = acx.member(b.r.buyer, "super_admin")[1]
    (waiting,) = lines(bell(b, admin), "approvals")
    assert waiting["title"].startswith("Approval pending: RFQ-")
    assert waiting["link_path"] == f"/approvals/{b.o.award['approval_id']}"
    b.q.decide(b.o.award["approval_id"])
    assert lines(bell(b, admin), "approvals") == []


def test_an_order_waits_for_the_vendor_then_its_invoice_for_accounts(acx: Acx) -> None:
    b = Bought(acx)
    admin = b.r.buyer.admin
    accounts = acx.member(b.r.buyer, "accounts_finance")[1]
    (order,) = lines(bell(b, admin), "acknowledge")
    assert order["link_path"] == f"/purchase-orders/{b.po_id}"
    assert lines(bell(b, accounts), "acknowledge") == []  # not the work of Accounts
    b.call("POST", f"purchase-orders/vendor/{b.po_id}/acknowledge", b.o.vendor.h, ok=200)
    assert lines(bell(b, admin), "acknowledge") == []

    yard = Yard(b, b.r.buyer, b.r.project_id)
    yard.grn(yard.challan(b.po_id, "4000"), "4000")
    line = {"line_ref": 1, "qty": "4000", "rate_paise": 60_000}
    bill = {"invoice_no": "I-7", "invoice_date": date.today().isoformat(), "lines": [line]}
    got = b.call("POST", f"invoices/me/orders/{b.po_id}", b.o.vendor.h, json=bill, ok=201)
    (invoice,) = lines(bell(b, accounts), "invoices")
    assert invoice["title"] == "Invoice I-7 to verify"
    assert invoice["link_path"] == f"/invoices/{got['id']}"

    # Nobody has pressed Verify yet, and it is already known not to match: Accounts is told,
    # the vendor is not.
    (wrong,) = events(b, "invoice_issue")
    assert wrong["title"] == "Invoice mismatch - I-7"
    assert [r["id"] for r in wrong["recipients"]] == ["accounts_finance"]
    send(b, "invoice_issue")
    (told,) = lines(bell(b, accounts), "message")
    assert (told["title"], told["link_path"]) == (wrong["title"], f"/invoices/{got['id']}")


def test_a_designation_without_its_own_list_has_messages_and_finished_ones_say_so(
    acx: Acx,
) -> None:
    b = Bought(acx, approve=False)
    approver, h = acx.member(b.r.buyer, "ceo")
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE notifications SET recipient_user_id = :u WHERE id = (SELECT id FROM"
                " notifications WHERE source_module = 'workflow' AND kind = 'action'"
                " AND org_id = :o AND link_path = :l LIMIT 1)"
            ),
            {"u": approver, "o": b.org_id, "l": f"/approvals/{b.o.award['approval_id']}"},
        )
    found = bell(b, h)
    assert (found["from"], found["count"]) == ("messages", 1)
    assert found["items"][0]["finished"] is False
    b.q.decide(b.o.award["approval_id"])
    again = bell(b, h)
    assert [i["finished"] for i in again["items"] if i["title"].startswith("Waiting")] == [True]


def test_the_bell_follows_the_chosen_project_and_refuses_a_strangers(acx: Acx) -> None:
    b = Bought(acx)
    admin = b.r.buyer.admin
    here = bell(b, admin, f"?project_id={b.r.project_id}")
    assert len(lines(here, "acknowledge")) == 1
    missing = b.call("GET", "analytics/bell?project_id=00000000-0000-0000-0000-000000000001", admin)
    assert missing.status_code == 404


def test_a_vendor_has_no_such_bell(acx: Acx) -> None:
    b = Bought(acx)
    assert b.call("GET", "analytics/bell", b.o.vendor.h).status_code in (403, 404)
