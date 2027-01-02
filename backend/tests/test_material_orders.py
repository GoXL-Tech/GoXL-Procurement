"""Material Master and real purchase orders: what a cancelled order leaves behind, what an
order from before the counting began does, and that nothing is counted twice or elsewhere.

`test_purchase_links.py` proves that an order and its cancellation arrive here at all.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind
from app.modules.materials import public
from app.platform.relay.public import drain
from tests.access_harness import Acx
from tests.test_bulk_orders import Desk
from tests.test_purchase_links import Bought, Company


def figures(b: Bought) -> tuple[float, float, float]:
    """ordered, cancelled, net ordered"""
    t = b.totals(b.r.project_id, b.r.item_id)
    return t["ordered"], t["cancelled"], t["net_ordered"]


def forget_the_order(org_id: uuid.UUID) -> None:
    """Make the company's orders look like ones issued before 30 Dec 2026, when Purchase
    Orders began to report them: they exist, and Material Master never heard of them."""
    with owner_engine().begin() as conn:
        for table in ("material_quantity_ledger", "material_price_history"):
            conn.execute(text(f"DELETE FROM {table} WHERE org_id = :o"), {"o": org_id})  # noqa: S608


# -- prices of cancelled orders ----------------------------------------------------------------


def test_the_price_of_a_cancelled_order_is_not_what_the_material_cost(acx: Acx) -> None:
    b = Bought(acx)
    path = f"materials/items/{b.r.item_id}/prices"
    assert b.call("GET", path, ok=200)["last_rate_paise"] == 40_000
    assert b.o.cancel(b.po_id, reason="wrong grade").status_code == 200
    after = b.call("GET", path, ok=200)
    assert (after["count"], after["purchases"]) == (0, [])
    assert {after[k] for k in after if k.endswith("_rate_paise")} == {None}


def test_the_price_that_replaces_it_is_the_only_one_left(acx: Acx) -> None:
    b = Bought(acx)
    assert b.o.cancel(b.po_id, reason="vendor withdrew").status_code == 200
    again = b.q.award(
        b.q.rank(2), reason="the first vendor withdrew", exception_reason="no one else is left"
    )
    b.q.decide(again.json()["approval_id"])
    drain()
    after = b.call("GET", f"materials/items/{b.r.item_id}/prices", ok=200)
    assert after["count"] == 1
    assert after["lowest_rate_paise"] == after["average_rate_paise"] == 50_000
    assert figures(b) == (8000, 4000, 4000)


# -- orders from before the counting began --------------------------------------------------------


def test_cancelling_an_order_never_counted_frees_nothing(acx: Acx) -> None:
    b = Bought(acx)
    forget_the_order(b.org_id)
    assert figures(b) == (0, 0, 0)  # not looked up, not back-filled
    assert b.o.cancel(b.po_id, reason="wrong grade").status_code == 200
    assert figures(b) == (0, 0, 0)
    # 10,000 are approved. Below zero would have let the project buy 14,000.
    assert b.ask("10001").status_code == 409
    assert b.ask("10000").status_code == 201


# -- once, and only here ------------------------------------------------------------------------


def test_repeated_deliveries_count_an_order_and_its_cancellation_once(acx: Acx) -> None:
    b = Bought(acx)

    def again() -> None:
        with owner_engine().begin() as conn:
            conn.execute(text("DELETE FROM relay_deliveries WHERE org_id = :o"), {"o": b.org_id})
            conn.execute(
                text("UPDATE outbox_events SET published_at = NULL WHERE org_id = :o"),
                {"o": b.org_id},
            )
        drain()

    again()
    assert figures(b) == (4000, 0, 4000)
    assert b.call("GET", f"materials/items/{b.r.item_id}/prices", ok=200)["count"] == 1
    assert b.o.cancel(b.po_id, reason="wrong grade").status_code == 200
    again()
    assert b.o.cancel(b.po_id, reason="wrong grade").status_code == 409
    assert figures(b) == (4000, 4000, 0)


def test_each_project_counts_only_its_own_orders(acx: Acx) -> None:
    d = Desk(acx)
    c = Company(acx, d.b.org_id, d.h)
    order = d.place()
    for project, quantity in ((d.p1, "500"), (d.p1, "300"), (d.p2, "200")):
        assert d.call_off(order, project, quantity=quantity).status_code == 201
    drain()
    drain()
    assert c.totals(d.p1, d.item)["ordered"] == 800
    assert c.totals(d.p2, d.item)["ordered"] == 200
    po = next(o for o in c.call("GET", "purchase-orders", ok=200) if o["project_id"] == d.p2)
    r = c.call("POST", f"purchase-orders/{po['id']}/cancel", json={"reason": "not needed"})
    assert r.status_code == 200, r.text
    drain()
    assert c.totals(d.p1, d.item)["net_ordered"] == 800
    assert c.totals(d.p2, d.item)["net_ordered"] == 0
    assert (
        c.call("GET", f"materials/items/{d.item}/prices", ok=200)["count"] == 2
    )  # p2 was cancelled


def test_another_company_cannot_touch_the_figures(acx: Acx) -> None:
    b, other = Bought(acx), Desk(acx)
    with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER) as db:
        line = db.scalar(
            text("SELECT id FROM material_project_lines WHERE item_id = :i"), {"i": b.r.item_id}
        )

    def report(kind: str) -> bool:
        """The same order, reported in another company's name."""
        with tenant_session(org_id=other.b.org_id, org_kind=OrgKind.BUYER) as db:
            return public.record_quantity(
                db,
                org_id=other.b.org_id,
                project_line_id=line,
                kind=kind,
                qty="1",
                source_module="purchase_orders",
                source_event_id=f"po:{b.po_id}:1:{kind}",
            )

    assert report("cancelled") is False  # that company never counted such an order
    with pytest.raises(IntegrityError):
        report("ordered")  # and the line is not its own
    assert figures(b) == (4000, 0, 4000)
    theirs = Company(acx, other.b.org_id, other.h)
    assert theirs.call("GET", f"materials/items/{b.r.item_id}/prices").status_code == 404
