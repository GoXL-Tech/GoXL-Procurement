"""Purchase orders: what the approved award turns into (screen 18, the POs tab).

Every test here starts from a real award on a real quotation from a real approved vendor,
and lets the approval engine and the relay raise the order, because the one rule this
module must never get wrong is that *the approval* generates the purchase order (BR-401).
Writing a PO directly in a test would prove nothing about the rule.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

import pytest
from sqlalchemy import text

from app.core.db import owner_engine, tenant_session
from app.core.errors import Forbidden
from app.core.events import publish
from app.core.principal import OrgKind, Principal
from app.modules.purchase_orders import public, service
from app.platform.relay.public import drain
from tests.access_harness import Acx
from tests.conftest import Org, World
from tests.test_quotations import Quoting
from tests.test_rfq import API
from tests.vendor_helpers import register, staff

CAPS = (
    "materials.catalogue",
    "requisitions.core",
    "rfq.core",
    "quotations.core",
    "purchase_orders.core",
)


class Ordered:
    """One purchase order, raised the only way there is: two vendors quote, the buyer
    awards L1, the `order` ladder approves, and the relay delivers the decision."""

    def __init__(self, acx: Acx, *, approve: bool = True) -> None:
        self.acx = acx
        self.q = Quoting(acx)
        self.h = self.q.h
        self.ready = self.q.ready
        acx.world.entitle(Org(self.ready.buyer.org_id, OrgKind.BUYER), *CAPS)
        self.q.order_rule()
        self.q.quote(self.q.vendor_a, basic_rate_paise=40_000, delivery_days=12, credit_days=45)
        self.q.quote(self.q.vendor_b, basic_rate_paise=50_000)
        self.award = self.q.award(self.q.rank(1)).json()
        self.vendor = self.q.vendor_a
        if approve:
            self.q.decide(self.award["approval_id"])

    def orders(self, **params: Any) -> Any:
        return self.acx.client.get(f"{API}/purchase-orders", params=params, headers=self.h)

    def only(self) -> dict[str, Any]:
        rows = self.orders().json()
        assert len(rows) == 1, rows
        return dict(rows[0])

    def counts(self) -> dict[str, Any]:
        r = self.acx.client.get(f"{API}/purchase-orders/counts", headers=self.h)
        assert r.status_code == 200, r.text
        return dict(r.json())

    def detail(self, po_id: str, headers: dict[str, str] | None = None) -> Any:
        return self.acx.client.get(f"{API}/purchase-orders/{po_id}", headers=headers or self.h)

    def cancel(self, po_id: str, headers: dict[str, str] | None = None, **body: Any) -> Any:
        return self.acx.client.post(
            f"{API}/purchase-orders/{po_id}/cancel", json=body, headers=headers or self.h
        )

    def vendor_orders(self, vendor: Any | None = None) -> Any:
        return self.acx.client.get(
            f"{API}/purchase-orders/vendor/mine", headers=(vendor or self.vendor).h
        )

    def acknowledge(self, po_id: str, vendor: Any | None = None) -> Any:
        return self.acx.client.post(
            f"{API}/purchase-orders/vendor/{po_id}/acknowledge",
            json=None,
            headers=(vendor or self.vendor).h,
        )

    def dispatch(self, po_id: str, vendor: Any | None = None, **body: Any) -> Any:
        payload = {"dispatched_on": dt.date.today().isoformat(), "reference": "LR-99812"}
        payload.update(body)
        return self.acx.client.post(
            f"{API}/purchase-orders/vendor/{po_id}/dispatch",
            json=payload,
            headers=(vendor or self.vendor).h,
        )


@pytest.fixture
def po(acx: Acx) -> Ordered:
    return Ordered(acx)


# -- BR-401: the approval raises the order ----------------------------------------------------


def test_the_approval_generates_the_purchase_order(po: Ordered) -> None:
    order = po.only()

    assert order["number"].startswith(f"PO-{dt.date.today().year}-")
    assert order["version"] == 1
    assert order["status"] == "issued"
    assert order["approval_id"] == po.award["approval_id"]
    assert order["award_id"] == po.award["id"]
    assert order["vendor_org_id"] == str(po.vendor.org_id)


def test_an_award_still_waiting_has_no_purchase_order(acx: Acx) -> None:
    waiting = Ordered(acx, approve=False)

    assert waiting.orders().json() == []


def test_a_rejected_award_raises_no_purchase_order(acx: Acx) -> None:
    rejected = Ordered(acx, approve=False)

    rejected.q.decide(rejected.award["approval_id"], "reject", comment="over the budget")

    assert rejected.orders().json() == []


def test_nobody_can_type_a_purchase_order(po: Ordered) -> None:
    """There is no create endpoint, because every figure already exists on the approved
    quotation and a person entering them again is a chance to differ from it."""
    r = po.acx.client.post(f"{API}/purchase-orders", json={}, headers=po.h)

    assert r.status_code == 405, r.text


def test_the_terms_are_copied_from_the_quotation_that_was_approved(po: Ordered) -> None:
    order = po.detail(po.only()["id"]).json()

    assert order["gst_bp"] == 1800
    assert order["credit_days"] == 45
    assert order["delivery_days"] == 12
    assert order["basic_value_paise"] == 160_000_000  # 4000 bags at Rs 400.00
    assert order["landed_value_paise"] == 160_000_000
    assert order["gst_amount_paise"] == 28_800_000
    assert order["total_paise"] == 188_800_000
    assert order["delivery_due"] == (dt.date.today() + dt.timedelta(days=12)).isoformat()


def test_the_line_names_the_item_the_requisition_asked_for(po: Ordered) -> None:
    """Aarya's goods receipt moves stock against this, so the line has to carry the item
    and the project line, not only a description."""
    lines = po.detail(po.only()["id"]).json()["lines"]

    assert len(lines) == 1, "an RFQ carries one item, so the order has one line"
    line = lines[0]
    assert line["line_ref"] == 1
    assert line["item_kind"] == "material"
    assert line["item_ref"] == po.ready.item_id
    assert line["project_line_id"] is not None
    assert line["description"] == "OPC 53 cement"
    assert line["uom"] == "bag"
    assert line["quantity"] == "4000.000"
    assert line["basic_rate_paise"] == 40_000


def test_a_second_delivery_of_the_same_decision_adds_nothing(po: Ordered) -> None:
    """The relay may deliver twice. One order per award is a database constraint, and the
    handler finds the order already there."""
    first = po.only()["id"]

    with tenant_session(org_id=po.ready.buyer.org_id, org_kind=OrgKind.BUYER) as db:
        again = service.issue_from_approval(
            db, org_id=po.ready.buyer.org_id, approval_id=uuid.UUID(po.award["approval_id"])
        )

    assert again == first
    assert len(po.orders().json()) == 1


def test_an_approval_that_is_not_an_award_raises_nothing(po: Ordered) -> None:
    """Requisitions and bills use the same engine; only an award of ours makes an order."""
    with tenant_session(org_id=po.ready.buyer.org_id, org_kind=OrgKind.BUYER) as db:
        made = service.issue_from_approval(
            db, org_id=po.ready.buyer.org_id, approval_id=uuid.uuid4()
        )

    assert made is None


# -- the tab and its counts -------------------------------------------------------------------


def test_the_counts_describe_the_live_orders(po: Ordered) -> None:
    counts = po.counts()

    assert counts["live"] == 1
    assert counts["live_value_paise"] == 188_800_000, "including GST, as the screen says"
    assert counts["awaiting_acknowledgement"] == 1
    assert counts["overdue"] == 0


def test_a_company_without_receipts_is_not_told_that_nothing_arrived(po: Ordered) -> None:
    """This company has not licensed Receive Material, so nobody is recording receipts. A
    0 would read as *nothing has arrived*, which is a different statement from *nobody is
    recording it*."""
    order = po.only()

    assert order["received"] is None
    assert set(order["not_available"]) == {"received"}


def _with_receipts(po: Ordered, accepted: dict[str, str]) -> dict[str, Any]:
    """Serve the order with a receipts reader in place, as the composition root wires one
    when the company has Receive Material."""
    from app.modules.purchase_orders.public import register_receipts

    register_receipts(lambda db, actor, po_ids=None: accepted)
    try:
        return dict(po.detail(po.only()["id"]).json())
    finally:
        register_receipts(None)


def test_what_was_accepted_shows_against_the_order_and_its_line(po: Ordered) -> None:
    line = po.only()
    detail = po.detail(line["id"]).json()
    ref = detail["lines"][0]["line_ref"]
    ordered = detail["lines"][0]["quantity"]

    order = _with_receipts(po, {f"{line['id']}:{ref}": ordered})

    assert order["received"]["status"] == "full"
    assert order["received"]["lines_received"] == order["received"]["lines_total"]
    assert order["lines"][0]["received_quantity"] == ordered
    assert order["not_available"] == [], "nothing on this order is unknown any more"


def test_an_order_that_has_fully_arrived_is_not_late(po: Ordered) -> None:
    from app.modules.purchase_orders.public import register_receipts

    line = po.only()
    ref = po.detail(line["id"]).json()["lines"][0]["line_ref"]
    with owner_engine().begin() as conn:
        conn.execute(
            text("UPDATE purchase_orders SET delivery_due = current_date - 5 WHERE id = :id"),
            {"id": line["id"]},
        )
    assert po.counts()["overdue"] == 1, "nobody has said that it arrived"
    try:
        for qty, late in (("1.000", 1), ("4000.000", 0)):
            register_receipts(lambda db, actor, po_ids=None, qty=qty: {f"{line['id']}:{ref}": qty})
            assert po.counts()["overdue"] == late
            assert po.only()["overdue"] is bool(late)
    finally:
        register_receipts(None)


def test_a_part_delivery_is_not_rounded_up_to_a_full_one(po: Ordered) -> None:
    line = po.only()
    detail = po.detail(line["id"]).json()
    ref = detail["lines"][0]["line_ref"]

    order = _with_receipts(po, {f"{line['id']}:{ref}": "1.000"})

    assert order["received"]["status"] == "part"
    assert order["received"]["lines_received"] == 0
    assert order["lines"][0]["received_quantity"] == "1.000"


def test_an_order_nothing_has_arrived_against_reads_as_none(po: Ordered) -> None:
    """With a reader in place, zero is now a true statement and is shown as one."""
    order = _with_receipts(po, {})

    assert order["received"]["status"] == "none"
    assert order["lines"][0]["received_quantity"] == "0"


def test_the_tabs_separate_live_orders_from_finished_ones(po: Ordered) -> None:
    po_id = po.only()["id"]
    assert len(po.orders(tab="open").json()) == 1
    assert po.orders(tab="closed").json() == []

    assert po.cancel(po_id, reason="the project was put on hold").status_code == 200

    assert po.orders(tab="open").json() == []
    assert len(po.orders(tab="closed").json()) == 1


def test_another_companys_order_is_not_readable(po: Ordered, acx: Acx) -> None:
    """404, not 403, so purchase-order identifiers cannot be probed."""
    other = Ordered(acx)

    r = po.detail(po.only()["id"], headers=other.h)

    assert r.status_code == 404


def test_someone_outside_the_project_does_not_see_its_orders(po: Ordered) -> None:
    outsider = staff(po.acx, po.ready.buyer, "purchase_orders.view")

    assert po.acx.client.get(f"{API}/purchase-orders", headers=outsider).json() == []
    assert po.detail(po.only()["id"], headers=outsider).status_code == 404


def test_the_document_carries_what_a_printed_order_needs(po: Ordered) -> None:
    """No PDF is generated here: the front end renders the screen it already has."""
    r = po.acx.client.get(f"{API}/purchase-orders/{po.only()['id']}/document", headers=po.h)

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["rfq_number"].startswith("RFQ-")
    assert body["purchase_order"]["lines"][0]["description"] == "OPC 53 cement"
    assert body["required_by"] is not None


# -- cancelling -------------------------------------------------------------------------------


def test_cancelling_needs_a_reason_and_keeps_it(po: Ordered) -> None:
    po_id = po.only()["id"]

    assert po.cancel(po_id).status_code == 422, "no reason at all"
    blank = po.cancel(po_id, reason="   ")
    assert blank.status_code == 409, "nor a reason made of spaces"

    done = po.cancel(po_id, reason="the vendor's GST registration was cancelled")
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "cancelled"
    assert done.json()["cancel_reason"].startswith("the vendor's GST")


def test_cancelling_needs_the_right(po: Ordered) -> None:
    viewer = staff(po.acx, po.ready.buyer, "purchase_orders.view_all")

    r = po.cancel(po.only()["id"], headers=viewer, reason="not mine to cancel")

    assert r.status_code == 403
    assert po.detail(po.only()["id"], headers=viewer).status_code == 200, "reading is allowed"


def test_a_cancelled_order_cannot_be_cancelled_again(po: Ordered) -> None:
    po_id = po.only()["id"]
    assert po.cancel(po_id, reason="project on hold").status_code == 200

    again = po.cancel(po_id, reason="changed my mind")

    assert again.status_code == 409
    assert "cancelled" in again.text


# -- the vendor's side ------------------------------------------------------------------------


def test_a_vendor_sees_its_own_order_with_its_line(po: Ordered) -> None:
    rows = po.vendor_orders()

    assert rows.status_code == 200, rows.text
    orders = rows.json()
    assert len(orders) == 1
    assert orders[0]["company_org_id"] == str(po.ready.buyer.org_id)
    assert orders[0]["lines"][0]["quantity"] == "4000.000"


def test_the_vendor_who_lost_sees_nothing(po: Ordered) -> None:
    assert po.vendor_orders(po.q.vendor_b).json() == []


def test_another_vendors_order_is_not_readable(po: Ordered, acx: Acx) -> None:
    outsider = register(acx)

    r = acx.client.get(f"{API}/purchase-orders/vendor/{po.only()['id']}", headers=outsider.h)

    assert r.status_code == 404


def test_a_buyer_cannot_acknowledge_on_the_vendors_behalf(po: Ordered) -> None:
    r = po.acx.client.post(
        f"{API}/purchase-orders/vendor/{po.only()['id']}/acknowledge", json=None, headers=po.h
    )

    assert r.status_code == 403


def test_the_vendor_acknowledges_and_the_count_falls(po: Ordered) -> None:
    """BR-402, the half that can be built: the confirmation is recorded and the company
    sees it. The push notice to the buyer waits on a platform piece - see the spec."""
    po_id = po.only()["id"]

    done = po.acknowledge(po_id)

    assert done.status_code == 200, done.text
    assert done.json()["status"] == "acknowledged"
    assert done.json()["acknowledged_at"] is not None
    assert po.counts()["awaiting_acknowledgement"] == 0
    assert po.counts()["live"] == 1, "acknowledged is still a live order"


def test_an_order_is_acknowledged_once(po: Ordered) -> None:
    po_id = po.only()["id"]
    assert po.acknowledge(po_id).status_code == 200

    again = po.acknowledge(po_id)

    assert again.status_code == 409
    assert "acknowledged" in again.text


def test_a_cancelled_order_cannot_be_acknowledged(po: Ordered) -> None:
    po_id = po.only()["id"]
    po.cancel(po_id, reason="raised against the wrong project")

    r = po.acknowledge(po_id)

    assert r.status_code == 409
    assert po.vendor_orders().json()[0]["cancel_reason"] is not None, "the vendor sees why"


def test_the_vendor_records_what_it_dispatched(po: Ordered) -> None:
    po_id = po.only()["id"]
    po.acknowledge(po_id)

    done = po.dispatch(po_id, reference="LR-4471/A")

    assert done.status_code == 200, done.text
    assert done.json()["dispatch_reference"] == "LR-4471/A"
    assert done.json()["dispatched_on"] == dt.date.today().isoformat()


def test_a_dispatch_needs_a_docket_number_and_a_date_that_has_happened(po: Ordered) -> None:
    po_id = po.only()["id"]

    assert po.dispatch(po_id, reference="").status_code == 422
    tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    future = po.dispatch(po_id, dispatched_on=tomorrow)
    assert future.status_code == 409
    assert "future" in future.text


# -- what Aarya's half reads ------------------------------------------------------------------


def test_goods_receipt_can_read_the_order_lines(po: Ordered) -> None:
    """Contract X5. The three-way match compares an invoice against these rates."""
    po_id = po.only()["id"]

    with tenant_session(org_id=po.ready.buyer.org_id, org_kind=OrgKind.BUYER) as db:
        lines = public.po_lines(db, uuid.UUID(po_id))

    assert len(lines) == 1
    assert lines[0]["basic_rate_paise"] == 40_000
    assert lines[0]["gst_bp"] == 1800
    assert lines[0]["quantity"] == "4000.000"


def test_a_company_without_the_licence_has_no_purchase_orders(acx: Acx) -> None:
    """404, never 403: an unlicensed module does not disclose that it exists."""
    unlicensed = Quoting(acx)  # licensed up to quotations, no purchase orders

    r = acx.client.get(f"{API}/purchase-orders", headers=unlicensed.h)

    assert r.status_code == 404


# -- BR-402, second half: the buyer is notified -----------------------------------------------


def _notices(po: Ordered, headers: dict[str, str] | None = None) -> list[dict[str, Any]]:
    r = po.acx.client.get(f"{API}/notifications", headers=headers or po.h)
    assert r.status_code == 200, r.text
    return [
        i
        for i in r.json()["items"]
        if i["source_module"] == "purchase_orders" and i["event_type"] == "po_acknowledged"
    ]


def test_the_buyer_is_told_when_the_vendor_acknowledges(po: Ordered) -> None:
    """The vendor's session writes the acknowledgement and publishes into the buying
    company's stream; the relay delivers it in that company's context and this module
    writes the notice. Driving it by hand would hide a break in that chain."""
    order = po.only()
    assert po.acknowledge(order["id"]).status_code == 200
    assert _notices(po) == []  # nothing until the relay runs

    drain()

    notices = _notices(po)
    assert len(notices) == 1
    assert notices[0]["title"] == f"Purchase order {order['number']} acknowledged by the vendor"
    assert notices[0]["kind"] == "info"
    assert notices[0]["subject_type"] == "purchase_order"
    assert notices[0]["subject_id"] == order["id"]
    assert notices[0]["link_path"] == f"/purchase-orders/{order['id']}"


def test_the_notice_goes_to_whoever_awarded_the_order(po: Ordered) -> None:
    """BR-402 says the buyer is notified but names no person, so the notice goes to the
    one the record already names. A colleague who had nothing to do with it is not told."""
    bystander = staff(po.acx, po.ready.buyer, "purchase_orders.view", "purchase_orders.view_all")
    po.acknowledge(po.only()["id"])

    drain()

    assert len(_notices(po)) == 1
    assert _notices(po, bystander) == []


def test_a_repeated_delivery_does_not_tell_the_buyer_twice(po: Ordered) -> None:
    po.acknowledge(po.only()["id"])

    drain()
    drain()

    assert len(_notices(po)) == 1


def test_an_acknowledgement_that_changed_nothing_tells_nobody(po: Ordered) -> None:
    """A second acknowledgement is refused, so there is no second event and no second
    notice: the publish sits inside the same guard as the status change."""
    po_id = po.only()["id"]
    assert po.acknowledge(po_id).status_code == 200
    again = po.acknowledge(po_id)

    drain()

    assert again.status_code == 409, again.text
    assert len(_notices(po)) == 1


def test_a_dispatch_on_its_own_tells_the_buyer_nothing(po: Ordered) -> None:
    """Only the acknowledgement has a rule behind it (BR-402). Dispatch details are what
    the vendor says it sent; no source asks for a notice, so none is invented."""
    assert po.dispatch(po.only()["id"]).status_code == 200

    drain()

    assert _notices(po) == []


# -- what the company has committed (the dashboard, Projects & Budget) ------------------------


def _reader(po: Ordered) -> Principal:
    """Somebody who may see every order of this company."""
    return Principal(
        user_id=po.ready.buyer.admin_id,
        org_id=po.ready.buyer.org_id,
        org_kind=OrgKind.BUYER,
        permissions=frozenset({service.VIEW_ALL}),
    )


def _committed(po: Ordered) -> dict[str, Any]:
    with tenant_session(org_id=po.ready.buyer.org_id, org_kind=OrgKind.BUYER) as db:
        return public.committed(db, _reader(po))


def test_the_committed_value_is_what_the_orders_carry(po: Ordered) -> None:
    committed = _committed(po)

    assert committed["total_committed_paise"] == 188_800_000, "the order's value, GST included"
    assert committed["projects"] == [
        {
            "project_id": str(po.ready.project_id),
            "orders": 1,
            "committed_paise": 188_800_000,
        }
    ]
    assert committed["by_month"] == [
        {
            "month": dt.date.today().strftime("%Y-%m"),
            "orders": 1,
            "committed_paise": 188_800_000,
        }
    ]


def test_an_acknowledged_order_is_still_committed(po: Ordered) -> None:
    assert po.acknowledge(po.only()["id"]).status_code == 200

    assert _committed(po)["total_committed_paise"] == 188_800_000


def test_a_finished_order_is_committed_money_even_though_it_is_not_live(po: Ordered) -> None:
    """The figure a budget needs is not the live value: an order that has been delivered
    and closed is money this company committed, and a budget that forgot it would read as
    unspent. Nothing closes an order yet - goods receipt is not built - so the status is
    set here directly, which is the one thing this test is not about.
    """
    with owner_engine().begin() as conn:
        conn.execute(
            text("UPDATE purchase_orders SET status = 'closed' WHERE id = :id"),
            {"id": uuid.UUID(po.only()["id"])},
        )

    assert po.counts()["live"] == 0, "a closed order is not live"
    assert po.counts()["live_value_paise"] == 0
    assert _committed(po)["total_committed_paise"] == 188_800_000


def test_a_withdrawn_order_commits_nothing(po: Ordered) -> None:
    assert po.cancel(po.only()["id"], reason="the project was put on hold").status_code == 200

    committed = _committed(po)

    assert committed["total_committed_paise"] == 0
    assert committed["projects"] == []
    assert committed["by_month"] == []


def test_another_companys_orders_are_not_in_this_companys_committed_figure(
    po: Ordered, acx: Acx
) -> None:
    other = Ordered(acx)

    assert _committed(other)["total_committed_paise"] == 188_800_000
    assert {row["project_id"] for row in _committed(po)["projects"]} == {str(po.ready.project_id)}


def test_a_vendor_company_cannot_read_what_a_buyer_committed(po: Ordered) -> None:
    actor = Principal(
        user_id=uuid.uuid4(),
        org_id=po.vendor.org_id,
        org_kind=OrgKind.VENDOR,
        permissions=frozenset({service.VIEW_ALL}),
    )

    with tenant_session(org_id=po.ready.buyer.org_id, org_kind=OrgKind.BUYER) as db:
        with pytest.raises(Forbidden):
            public.committed(db, actor)


def test_somebody_outside_the_project_sees_none_of_its_commitment(po: Ordered) -> None:
    """The same project scope the listing applies: a person on no project has no figure,
    rather than the company's total."""
    user_id = uuid.uuid4()
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, org_id, full_name, email, status)"
                " VALUES (:id, :o, 'Outsider', :e, 'active')"
            ),
            {"id": user_id, "o": po.ready.buyer.org_id, "e": f"{user_id}@example.test"},
        )
    outsider = Principal(
        user_id=user_id,
        org_id=po.ready.buyer.org_id,
        org_kind=OrgKind.BUYER,
        permissions=frozenset({"purchase_orders.view"}),
    )

    with tenant_session(org_id=po.ready.buyer.org_id, org_kind=OrgKind.BUYER) as db:
        assert public.committed(db, outsider)["total_committed_paise"] == 0


# -- the call-off order (Bulk Orders, contract BO) ---------------------------------------------


class CalledOff:
    """A company with a project and an approved-vendor organisation, and one call-off
    released against a bulk order. The event is published exactly as `bulk_orders` sends
    it; nothing here reaches into that module."""

    def __init__(self, world: World, **over: Any) -> None:
        self.world = world
        self.org = world.org()
        world.entitle(self.org, *CAPS, "vendors.management")
        self.vendor = world.org(OrgKind.VENDOR)
        self.user_id = uuid.uuid4()
        with owner_engine().begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, org_id, full_name, email, status)"
                    " VALUES (:id, :o, 'Site', :e, 'active')"
                ),
                {"id": self.user_id, "o": self.org.id, "e": f"{self.user_id}@example.test"},
            )
            # Nothing is issued to a vendor the company has not approved (PO-3).
            conn.execute(
                text(
                    "INSERT INTO vendor_profiles (org_id, display_name, gstin, vendor_kind,"
                    " product_categories)"
                    " VALUES (:v, 'Shree Traders', :g, 'material_supplier', '{cement}')"
                ),
                {"v": self.vendor.id, "g": uuid.uuid4().hex[:15].upper()},
            )
            conn.execute(
                text(
                    "INSERT INTO buyer_vendor_relationships (id, org_id, vendor_org_id,"
                    " buyer_name, status, initiated_by)"
                    " VALUES (:id, :o, :v, 'Buyer', 'approved', 'buyer')"
                ),
                {"id": uuid.uuid4(), "o": self.org.id, "v": self.vendor.id},
            )
        self.headers = world.user(
            self.org, "purchase_orders.view", "purchase_orders.view_all", "projects.view_all"
        )
        admin = world.user(self.org, "projects.manage", "projects.view_all")
        project = world.client.post(
            "/api/v1/projects",
            json={
                "code": f"EPC-{uuid.uuid4().hex[:6].upper()}",
                "name": "Dahej Utilities",
                "business_model": "epc",
            },
            headers=admin,
        )
        assert project.status_code == 201, project.text
        self.project_id = project.json()["id"]
        # A real material on the project: the order reports what it ordered against it.
        master = world.user(self.org, "materials.view", "materials.manage")
        item = world.client.post(
            f"{API}/materials/items",
            json={"item_code": "CEM-001", "description": "OPC 53 cement", "uom": "bag"},
            headers=master,
        )
        assert item.status_code == 201, item.text
        item_id = item.json()["id"]
        line_id = str(uuid.uuid4())
        with owner_engine().begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO material_project_lines (id, org_id, project_id, item_id,"
                    " approved_qty) VALUES (:id, :o, :p, :i, 10000)"
                ),
                {"id": line_id, "o": self.org.id, "p": self.project_id, "i": item_id},
            )
        self.call_off_id = str(uuid.uuid4())
        self.payload: dict[str, Any] = {
            "call_off_id": self.call_off_id,
            "call_off_number": "CO-2026-0007",
            "bulk_order_id": str(uuid.uuid4()),
            "bulk_order_number": "BPO-2026-0003",
            "vendor_org_id": str(self.vendor.id),
            "project_id": self.project_id,
            "project_line_id": line_id,
            "department_id": None,
            "item_id": item_id,
            "item_code": "CEM-001",
            "description": "OPC 53 cement",
            "uom": "bag",
            "quantity": "500.000",
            "rate_paise": 41_000,
            "freight_paise": 250_000,
            "gst_bp": 2800,
            "advance_bp": 1000,
            "credit_days": 45,
            "required_by": (dt.date.today() + dt.timedelta(days=12)).isoformat(),
            "site_name": "Dahej site",
            "store_id": None,
            "terms": "CALL-OFF against bulk order BPO-2026-0003 - deliver to site: Dahej site",
            "released_by": str(self.user_id),
        }
        self.payload.update(over)

    def release(self) -> None:
        with tenant_session(org_id=self.org.id, org_kind=OrgKind.BUYER) as db:
            publish(
                db,
                org_id=self.org.id,
                module="bulk_orders",
                event_type="bulk_orders.call_off_released",
                version=1,
                payload=self.payload,
            )
        drain()

    def orders(self) -> list[dict[str, Any]]:
        r = self.world.client.get(f"{API}/purchase-orders", headers=self.headers)
        assert r.status_code == 200, r.text
        return list(r.json())

    def only(self) -> dict[str, Any]:
        rows = self.orders()
        assert len(rows) == 1, rows
        return dict(rows[0])


@pytest.fixture
def call_off(world: World) -> CalledOff:
    site = CalledOff(world)
    site.release()
    return site


def test_a_call_off_raises_the_order_at_the_bulk_rate(call_off: CalledOff) -> None:
    order = call_off.only()

    assert order["number"].startswith(f"PO-{dt.date.today().year}-")
    assert order["status"] == "issued"
    assert order["call_off_id"] == call_off.call_off_id
    assert order["source_reference"] == "CO-2026-0007 against bulk order BPO-2026-0003"
    # 500 bags at Rs 410 = Rs 205,000, plus Rs 2,500 freight, plus 28% GST
    assert order["basic_value_paise"] == 20_500_000
    assert order["landed_value_paise"] == 20_750_000
    assert order["gst_amount_paise"] == 5_810_000
    assert order["total_paise"] == 26_560_000


def test_a_call_off_order_carries_no_award_chain(call_off: CalledOff) -> None:
    """There is no award and no approval of its own, and none is missing: the bulk order
    was approved at its whole value when it was placed."""
    order = call_off.only()

    assert order["rfq_id"] is None
    assert order["quotation_id"] is None
    assert order["award_id"] is None
    assert order["approval_id"] is None


def test_the_order_is_due_on_the_day_the_site_asked_for(call_off: CalledOff) -> None:
    order = call_off.only()

    assert order["delivery_due"] == call_off.payload["required_by"]
    assert order["delivery_days"] == 12
    assert order["overdue"] is False


def test_the_line_is_the_material_the_site_called_off(call_off: CalledOff) -> None:
    detail = call_off.world.client.get(
        f"{API}/purchase-orders/{call_off.only()['id']}", headers=call_off.headers
    ).json()

    line = detail["lines"][0]
    assert line["description"] == "OPC 53 cement"
    assert line["uom"] == "bag"
    assert line["quantity"] == "500.000"
    assert line["basic_rate_paise"] == 41_000
    assert line["item_ref"] == call_off.payload["item_id"]
    assert line["project_line_id"] == call_off.payload["project_line_id"]


def test_the_same_call_off_delivered_twice_raises_one_order(call_off: CalledOff) -> None:
    first = call_off.only()["id"]

    call_off.release()

    assert [o["id"] for o in call_off.orders()] == [first]


def test_bulk_orders_is_told_which_call_off_the_order_was_for(call_off: CalledOff) -> None:
    """`bulk_orders` shows "PO not issued yet" until `po_issued` carries `call_off_id`."""
    with owner_engine().begin() as conn:
        payload = conn.execute(
            text(
                "SELECT payload FROM outbox_events WHERE event_type ="
                " 'purchase_orders.po_issued' AND org_id = :o"
            ),
            {"o": call_off.org.id},
        ).scalar_one()

    assert payload["call_off_id"] == call_off.call_off_id
    assert payload["rfq_id"] is None
    assert payload["number"] == call_off.only()["number"]


def test_an_award_order_says_it_is_not_a_call_off(po: Ordered) -> None:
    order = po.only()

    assert order["call_off_id"] is None
    assert order["source_reference"] is None
    assert "call_off_id" not in order["not_available"], "null here is a fact, not a gap"


def test_a_call_off_order_prints_what_it_came_from(call_off: CalledOff) -> None:
    document = call_off.world.client.get(
        f"{API}/purchase-orders/{call_off.only()['id']}/document", headers=call_off.headers
    ).json()

    assert document["rfq_number"] is None, "a call-off order has no RFQ"
    assert document["approval_id"] is None
    assert document["source_reference"] == "CO-2026-0007 against bulk order BPO-2026-0003"
    assert document["required_by"] == call_off.payload["required_by"]


def test_a_site_that_asked_for_yesterday_still_gets_its_order(world: World) -> None:
    """A need-by date already past is not quietly moved: the order is issued and shows as
    overdue from the start, which is the truth the site and the vendor both need."""
    late = CalledOff(world, required_by=(dt.date.today() - dt.timedelta(days=2)).isoformat())
    late.release()

    order = late.only()

    assert order["delivery_days"] == 0
    assert order["overdue"] is True
