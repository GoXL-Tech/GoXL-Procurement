"""Quotations and the comparative statement (screens 14b and 15).

The vendors here are real - registered, invited, accepted and approved - and the RFQ they
quote against is a real released one, because the rules being tested are about who may
quote and what the figures come to, and a short cut past either would prove nothing.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text

from app.core.db import tenant_session
from app.core.principal import OrgKind
from app.modules.quotations import public
from app.platform.relay.public import drain
from tests.access_harness import Acx
from tests.conftest import Org
from tests.test_rfq import API, DEADLINE, Ready
from tests.vendor_helpers import Vendor, act, check, invite, register, staff

CAPS = ("materials.catalogue", "requisitions.core", "rfq.core", "quotations.core")

QUOTE: dict[str, Any] = {
    "basic_rate_paise": 40000,
    "gst_bp": 1800,
    "delivery_days": 15,
    "validity_days": 30,
    "technical_compliance": "compliant",
}


class Quoting:
    """An open RFQ for 4000 bags of cement, with two approved vendors able to quote on it.

    The project line behind it carries a CAPEX rate of Rs 410.50 a bag (`Ready`), and no
    tender or benchmark rate at all, which is what the reference-rate tests lean on.
    """

    def __init__(self, acx: Acx) -> None:
        self.acx = acx
        self.ready = Ready(acx)
        self.h = self.ready.h
        acx.world.entitle(Org(self.ready.buyer.org_id, OrgKind.BUYER), *CAPS)
        self.vendor_a = self.ready.vendor
        self.vendor_b = self._approved_vendor()
        made = acx.client.post(
            f"{API}/rfq",
            json={
                "requisition_id": self.ready.requisition_id,
                "vendor_org_ids": [str(self.vendor_a.org_id), str(self.vendor_b.org_id)],
                "quotation_deadline": DEADLINE,
            },
            headers=self.h,
        )
        assert made.status_code == 201, made.text
        self.rfq_id = made.json()["id"]
        released = acx.client.post(f"{API}/rfq/{self.rfq_id}/release", json={}, headers=self.h)
        assert released.status_code == 200, released.text

    def _approved_vendor(self) -> Vendor:
        v = register(self.acx)
        rel = invite(self.acx, self.ready.buyer, v)["id"]
        act(self.acx, v.h, f"vendors/me/relationships/{rel}/accept")
        check(self.acx, self.h, self.ready.buyer, v, rel)
        act(self.acx, self.h, f"vendors/relationships/{rel}/approve")
        return v

    def quote(self, vendor: Vendor, **over: Any) -> Any:
        body = dict(QUOTE)
        body.update(over)
        return self.acx.client.post(
            f"{API}/quotations/rfqs/{self.rfq_id}/quote", json=body, headers=vendor.h
        )

    def comparison(self, headers: dict[str, str] | None = None) -> Any:
        return self.acx.client.get(
            f"{API}/quotations/rfqs/{self.rfq_id}/comparison", headers=headers or self.h
        )

    def award(self, quotation_id: str, **over: Any) -> Any:
        body: dict[str, Any] = {"quotation_id": quotation_id}
        body.update(over)
        return self.acx.client.post(
            f"{API}/quotations/rfqs/{self.rfq_id}/award", json=body, headers=self.h
        )

    def rank(self, position: int) -> str:
        quotes = self.comparison().json()["quotes"]
        return str(next(q for q in quotes if q["rank"] == position)["id"])

    def order_rule(self) -> None:
        r = self.acx.client.put(
            f"{API}/approvals/rules/order",
            json={"bands": [{"up_to_paise": None, "steps": ["project_manager"]}]},
            headers=self.h,
        )
        assert r.status_code == 200, r.text

    def decide(self, approval_id: str, outcome: str = "approve", **body: Any) -> Any:
        r = self.acx.client.post(
            f"{API}/approvals/{approval_id}/{outcome}", json=body, headers=self.ready.approver
        )
        assert r.status_code == 200, r.text
        # The engine publishes, the relay delivers, this module settles the award. Driving
        # that by hand would hide a break in the chain.
        drain()
        return r


@pytest.fixture
def q(acx: Acx) -> Quoting:
    return Quoting(acx)


# -- the arithmetic ---------------------------------------------------------------------------


def test_a_quote_is_costed_from_the_rfqs_quantity_not_the_vendors_word(q: Quoting) -> None:
    """The vendor sends a rate and its charges. The quantity comes from the RFQ, so a
    vendor cannot quote a cheap rate against a quantity of its own choosing."""
    r = q.quote(q.vendor_a, freight_paise=500_000, other_charges_paise=100_000)

    assert r.status_code == 201, r.text
    body = r.json()
    # 4000 bags at Rs 400.00 = Rs 16,00,000, plus Rs 5,000 freight and Rs 1,000 other
    assert body["basic_value_paise"] == 160_000_000
    assert body["landed_value_paise"] == 160_600_000
    assert body["landed_rate_paise"] == 40_150  # per bag, ex-GST
    assert body["gst_amount_paise"] == 28_908_000  # 18% of the landed value
    assert body["total_paise"] == 189_508_000


def test_the_landed_rate_decides_the_order_not_the_basic_rate(q: Quoting) -> None:
    """BR-305. A cheap rate with heavy freight is not L1."""
    q.quote(q.vendor_a, basic_rate_paise=39_000, freight_paise=10_000_000)
    q.quote(q.vendor_b, basic_rate_paise=40_000, freight_paise=0)

    by_rank = {row["rank"]: row for row in q.comparison().json()["quotes"]}

    assert by_rank[1]["basic_rate_paise"] == 40_000, "the dearer basic rate lands cheaper"
    assert by_rank[2]["basic_rate_paise"] == 39_000


def test_quotes_at_the_same_landed_rate_share_a_rank(q: Quoting) -> None:
    q.quote(q.vendor_a)
    q.quote(q.vendor_b)

    assert sorted(row["rank"] for row in q.comparison().json()["quotes"]) == [1, 1]


# -- who may quote ----------------------------------------------------------------------------


def test_only_an_invited_vendor_may_quote(q: Quoting, acx: Acx) -> None:
    """404, not 403: a vendor nobody invited must not learn the RFQ exists."""
    outsider = register(acx)

    assert q.quote(outsider).status_code == 404


def test_a_vendor_quotes_once(q: Quoting) -> None:
    """BR-304: a submitted quote is sealed. A revision belongs to a negotiation round."""
    assert q.quote(q.vendor_a).status_code == 201

    again = q.quote(q.vendor_a, basic_rate_paise=1)

    assert again.status_code == 409
    assert "negotiation" in again.text


def test_a_vendor_cannot_quote_before_the_rfq_is_released(acx: Acx) -> None:
    """Nothing reaches a vendor until the RFQ is open, so a draft is not quotable."""
    ready = Ready(acx)
    acx.world.entitle(Org(ready.buyer.org_id, OrgKind.BUYER), *CAPS)
    made = ready.create()
    assert made.status_code == 201, made.text

    r = acx.client.post(
        f"{API}/quotations/rfqs/{made.json()['id']}/quote", json=QUOTE, headers=ready.vendor.h
    )

    assert r.status_code == 404, r.text


def test_a_buyer_cannot_place_a_quote(q: Quoting) -> None:
    r = q.acx.client.post(f"{API}/quotations/rfqs/{q.rfq_id}/quote", json=QUOTE, headers=q.h)

    assert r.status_code == 403


def test_a_vendor_sees_only_its_own_quotes(q: Quoting) -> None:
    q.quote(q.vendor_a)
    q.quote(q.vendor_b)

    mine = q.acx.client.get(f"{API}/quotations/mine", headers=q.vendor_a.h)

    assert mine.status_code == 200, mine.text
    assert len(mine.json()) == 1, "the other vendor's quote is not this vendor's business"


# -- the statement ----------------------------------------------------------------------------


def test_the_counts_describe_the_quotes_on_the_table(q: Quoting) -> None:
    q.quote(q.vendor_a, basic_rate_paise=40_000)
    q.quote(q.vendor_b, basic_rate_paise=50_000)

    counts = q.comparison().json()["counts"]

    assert counts["quotes"] == 2
    assert counts["lowest_landed_rate_paise"] == 40_000
    assert counts["highest_landed_rate_paise"] == 50_000
    assert counts["spread_over_l1_bp"] == 2500, "25% dearer than L1"
    assert counts["average_landed_rate_paise"] == 45_000


def test_a_landed_rate_above_the_capex_rate_is_flagged(q: Quoting) -> None:
    """BR-306. The project line carries a CAPEX rate of Rs 410.50 a bag."""
    q.quote(q.vendor_a, basic_rate_paise=40_000)  # under
    q.quote(q.vendor_b, basic_rate_paise=45_000)  # over

    rows = {row["basic_rate_paise"]: row for row in q.comparison().json()["quotes"]}

    assert rows[40_000]["above_reference"] == []
    assert rows[45_000]["above_reference"] == ["capex"]


def test_a_reference_nobody_recorded_is_named_not_zeroed(q: Quoting) -> None:
    """No tender rate was set on this project line, and no benchmark rate either. Showing
    them as 0 would read as a free item."""
    q.quote(q.vendor_a)

    body = q.comparison().json()

    assert body["references"]["capex_rate_paise"] == 41_050
    assert body["references"]["tender_rate_paise"] is None
    assert body["references"]["market_rate_paise"] is None
    assert set(body["not_available"]) == {"tender_rate_paise", "market_rate_paise"}
    assert body["counts"]["saving_against_tender_paise"] is None


def test_no_recommendation_is_invented(q: Quoting) -> None:
    """The AI recommendation needs `ai_gateway` and vendor performance figures. Neither
    exists, and a score made up here would be a fabricated number inside a money decision
    (BR-905)."""
    q.quote(q.vendor_a)

    assert q.comparison().json()["recommendation"] is None


def test_the_statement_says_whether_a_quote_has_outlived_its_validity(q: Quoting) -> None:
    """Quote validity expiry is an open founder question, so this is reported as a fact and
    acted on by nobody."""
    q.quote(q.vendor_a, validity_days=30)

    assert q.comparison().json()["quotes"][0]["expired"] is False


def test_the_statement_carries_the_companys_own_sourcing_rules(q: Quoting) -> None:
    """The screen needs them to ask for a justification before the award is refused."""
    q.quote(q.vendor_a)

    body = q.comparison().json()

    assert body["minimum_quotations"] == 2
    assert body["non_l1_reason_required"] is True


def test_another_companys_statement_is_not_readable(q: Quoting, acx: Acx) -> None:
    """404, not 403, so RFQ identifiers cannot be probed."""
    other = Ready(acx)
    acx.world.entitle(Org(other.buyer.org_id, OrgKind.BUYER), *CAPS)

    assert q.comparison(headers=other.h).status_code == 404


def test_a_company_without_the_licence_has_no_statement(acx: Acx) -> None:
    """404 even for its own RFQ: an unlicensed module does not disclose that it exists."""
    ready = Ready(acx)  # rfq.core, but no quotations.core
    rfq_id = ready.create().json()["id"]

    r = acx.client.get(f"{API}/quotations/rfqs/{rfq_id}/comparison", headers=ready.h)

    assert r.status_code == 404


# -- the award --------------------------------------------------------------------------------


def test_awarding_l1_needs_no_reason(q: Quoting) -> None:
    q.order_rule()
    q.quote(q.vendor_a, basic_rate_paise=40_000)
    q.quote(q.vendor_b, basic_rate_paise=50_000)

    r = q.award(q.rank(1))

    assert r.status_code == 201, r.text
    body = r.json()
    assert body["awarded_rank"] == 1
    assert body["quotes_compared"] == 2
    assert body["status"] == "pending_approval"
    assert body["approval_id"] is not None


def test_awarding_anyone_else_needs_a_reason(q: Quoting) -> None:
    """BR-308."""
    q.order_rule()
    q.quote(q.vendor_a, basic_rate_paise=40_000)
    q.quote(q.vendor_b, basic_rate_paise=50_000)

    refused = q.award(q.rank(2))
    assert refused.status_code == 409
    assert "L1" in refused.text

    quick = "the only vendor that can deliver inside 10 days"
    # It is also above the most this project may pay, which is a second thing to explain.
    over = q.award(q.rank(2), reason=quick)
    assert over.status_code == 409 and "most the project can pay" in over.text, over.text
    allowed = q.award(q.rank(2), reason=quick, exception_reason="agreed with the client")
    assert allowed.status_code == 201, allowed.text
    assert allowed.json()["awarded_rank"] == 2


def test_too_few_quotations_need_a_written_justification(q: Quoting) -> None:
    """BR-307. The company compares at least two quotations before an award."""
    q.order_rule()
    q.quote(q.vendor_a)
    only = q.rank(1)

    refused = q.award(only)
    assert refused.status_code == 409
    assert "justification" in refused.text

    allowed = q.award(only, below_min_quotes_reason="single source: proprietary item")
    assert allowed.status_code == 201, allowed.text
    assert allowed.json()["below_min_quotes_reason"].startswith("single source")


def test_the_rank_the_award_was_made_at_is_kept(q: Quoting) -> None:
    """A later quote must not rewrite the record of what was compared."""
    q.order_rule()
    q.quote(q.vendor_a, basic_rate_paise=50_000)
    awarded = q.award(
        q.rank(1),
        below_min_quotes_reason="only one vendor responded",
        exception_reason="the site cannot wait",
    ).json()

    q.quote(q.vendor_b, basic_rate_paise=40_000)  # cheaper, and far too late

    assert awarded["awarded_rank"] == 1
    assert awarded["quotes_compared"] == 1
    assert q.comparison().json()["award"]["quotes_compared"] == 1


def test_awarding_needs_the_right(q: Quoting) -> None:
    """A user who may read the statement may not award from it."""
    q.order_rule()
    q.quote(q.vendor_a)
    q.quote(q.vendor_b)
    viewer = staff(q.acx, q.ready.buyer, "quotations.view_all", "rfq.view_all")

    r = q.acx.client.post(
        f"{API}/quotations/rfqs/{q.rfq_id}/award",
        json={"quotation_id": q.rank(1)},
        headers=viewer,
    )

    assert r.status_code == 403
    assert q.comparison(headers=viewer).status_code == 200, "but reading is allowed"


def test_one_award_at_a_time(q: Quoting) -> None:
    q.order_rule()
    q.quote(q.vendor_a, basic_rate_paise=40_000)
    q.quote(q.vendor_b, basic_rate_paise=50_000)
    assert q.award(q.rank(1)).status_code == 201

    second = q.award(q.rank(2), reason="changed my mind")

    assert second.status_code == 409
    assert "pending_approval" in second.text


def test_an_award_waits_for_the_order_ladder_and_then_settles(q: Quoting) -> None:
    """The founder's rule is that final approval generates the purchase order. This module
    takes the award to the `order` ladder; Y11 reads the approved award."""
    q.order_rule()
    q.quote(q.vendor_a, basic_rate_paise=40_000)
    q.quote(q.vendor_b, basic_rate_paise=50_000)
    awarded = q.award(q.rank(1)).json()

    q.decide(awarded["approval_id"])

    settled = q.acx.client.get(f"{API}/quotations/rfqs/{q.rfq_id}/award", headers=q.h).json()
    assert settled["status"] == "approved"
    assert settled["settled_at"] is not None


def test_a_rejected_award_can_be_replaced(q: Quoting) -> None:
    q.order_rule()
    q.quote(q.vendor_a, basic_rate_paise=40_000)
    q.quote(q.vendor_b, basic_rate_paise=50_000)
    first = q.award(q.rank(1)).json()

    q.decide(first["approval_id"], "reject", comment="the rate is above the budget")

    again = q.award(
        q.rank(2),
        reason="L1 withdrew after the rejection",
        exception_reason="no other vendor is left",
    )
    assert again.status_code == 201, again.text
    assert again.json()["awarded_rank"] == 2


# -- what purchase orders will read -----------------------------------------------------------


def test_the_approved_award_carries_the_terms_the_vendor_quoted(q: Quoting) -> None:
    """Y11 raises the purchase order from this, so the PO is made from the offer that was
    approved rather than from anything re-entered by hand."""
    q.order_rule()
    q.quote(q.vendor_a, basic_rate_paise=40_000, delivery_days=12, credit_days=45)
    q.quote(q.vendor_b, basic_rate_paise=50_000)
    awarded = q.award(q.rank(1)).json()
    q.decide(awarded["approval_id"])

    with tenant_session(org_id=q.ready.buyer.org_id, org_kind=OrgKind.BUYER) as db:
        found = public.approved_award(db, uuid.UUID(awarded["approval_id"]))

    assert found is not None
    assert found["vendor_org_id"] == q.vendor_a.org_id
    assert found["basic_rate_paise"] == 40_000
    assert found["delivery_days"] == 12
    assert found["credit_days"] == 45
    assert found["quantity"] == "4000.000"
    assert found["landed_value_paise"] == 160_000_000


def test_an_award_still_waiting_is_not_offered_to_purchase_orders(q: Quoting) -> None:
    q.order_rule()
    q.quote(q.vendor_a)
    q.quote(q.vendor_b)
    awarded = q.award(q.rank(1)).json()

    with tenant_session(org_id=q.ready.buyer.org_id, org_kind=OrgKind.BUYER) as db:
        assert public.approved_award(db, uuid.UUID(awarded["approval_id"])) is None


def test_the_rfq_queue_can_count_the_quotes(q: Quoting) -> None:
    q.quote(q.vendor_a)
    q.quote(q.vendor_b)

    with tenant_session(org_id=q.ready.buyer.org_id, org_kind=OrgKind.BUYER) as db:
        counts = public.quote_counts(db, [uuid.UUID(q.rfq_id)])

    assert counts == {q.rfq_id: 2}


# -- the submission reaches the buyer's event stream ------------------------------------------


def _submitted_events(buyer_org: uuid.UUID) -> list[dict[str, Any]]:
    with tenant_session(org_id=buyer_org, org_kind=OrgKind.BUYER) as db:
        rows = db.execute(
            text(
                "SELECT event_version, payload FROM outbox_events"
                " WHERE event_type = 'quotations.quote_submitted' ORDER BY id"
            )
        ).all()
    return [{"version": r.event_version, **r.payload} for r in rows]


def test_a_vendors_quote_is_published_in_the_buyers_stream(q: Quoting) -> None:
    """The vendor's own session cannot write an event for the buying company; the SQL
    function does it on its behalf (core migration 0003). Without this the fact reached
    the buyer's tables and nothing downstream could ever react to it."""
    made = q.quote(q.vendor_a)
    assert made.status_code == 201, made.text

    events = _submitted_events(q.ready.buyer.org_id)

    assert len(events) == 1
    assert events[0]["version"] == 1
    assert events[0]["rfq_id"] == q.rfq_id
    assert events[0]["quotation_id"] == made.json()["id"]
    assert events[0]["vendor_org_id"] == str(q.vendor_a.org_id)


def test_the_published_event_carries_no_commercial_terms(q: Quoting) -> None:
    """BR-304 seals a quotation until the deadline. A consumer knows nothing about
    deadlines, so the rate and the values are deliberately not in the payload."""
    q.quote(q.vendor_a, basic_rate_paise=40_000)

    payload = _submitted_events(q.ready.buyer.org_id)[0]

    assert set(payload) == {"version", "rfq_id", "quotation_id", "vendor_org_id"}
    assert "40000" not in str(payload)


def test_each_vendors_quote_is_published_once(q: Quoting) -> None:
    q.quote(q.vendor_a)
    q.quote(q.vendor_b)

    vendors = [e["vendor_org_id"] for e in _submitted_events(q.ready.buyer.org_id)]

    assert sorted(vendors) == sorted([str(q.vendor_a.org_id), str(q.vendor_b.org_id)])


def test_a_refused_quote_publishes_nothing(q: Quoting) -> None:
    """One quote per vendor per RFQ. The second attempt is refused, and the stream must
    not carry a fact that never happened."""
    q.quote(q.vendor_a)
    again = q.quote(q.vendor_a, basic_rate_paise=39_000)

    assert again.status_code == 409, again.text
    assert len(_submitted_events(q.ready.buyer.org_id)) == 1


# -- BR-313: the statement refreshes with the negotiated rates ---------------------------------


def _negotiated(rates: dict[str, dict[str, int]] | None, chosen: str | None = None) -> None:
    """Stand in for Negotiation & Reverse Auction, which the composition root wires when a
    company has licensed it. Keyed by vendor organisation, as `negotiated_rates` keys it."""
    from app.modules.quotations.public import register_negotiated

    if rates is None:
        register_negotiated(None)
        return
    result = {
        "negotiation_id": str(uuid.uuid4()),
        "vendor_org_id": chosen or next(iter(rates)),
        "basic_rate_paise": 0,
        "landed_rate_paise": 0,
        "rates": {
            vendor: {
                "quotation_id": str(uuid.uuid4()),
                "basic_rate_paise": r["basic_rate_paise"],
                "landed_rate_paise": r["landed_rate_paise"],
            }
            for vendor, r in rates.items()
        },
    }
    register_negotiated(lambda db, rfq_id: result)


@pytest.fixture
def negotiable(q: Quoting) -> Any:
    """Two live quotes, and the negotiation reader taken away again afterwards because it
    is global to the process."""
    q.quote(q.vendor_a, basic_rate_paise=40_000)
    q.quote(q.vendor_b, basic_rate_paise=42_000)
    yield q
    _negotiated(None)


def test_without_a_negotiation_nothing_on_the_statement_is_negotiated(negotiable: Quoting) -> None:
    _negotiated(None)

    body = negotiable.comparison().json()

    assert body["negotiated"] is False
    assert [quote["negotiated"] for quote in body["quotes"]] == [False, False]
    assert {q["basic_rate_paise"] for q in body["quotes"]} == {40_000, 42_000}


def test_the_statement_refreshes_with_what_the_negotiation_settled(
    negotiable: Quoting,
) -> None:
    _negotiated(
        {
            str(negotiable.vendor_a.org_id): {
                "basic_rate_paise": 39_000,
                "landed_rate_paise": 39_000,
            },
            str(negotiable.vendor_b.org_id): {
                "basic_rate_paise": 37_000,
                "landed_rate_paise": 37_000,
            },
        }
    )

    body = negotiable.comparison().json()

    assert body["negotiated"] is True
    rates = {q["vendor_org_id"]: q["basic_rate_paise"] for q in body["quotes"]}
    assert rates[str(negotiable.vendor_a.org_id)] == 39_000
    assert rates[str(negotiable.vendor_b.org_id)] == 37_000
    assert all(q["negotiated"] for q in body["quotes"])


def test_the_ranking_follows_the_negotiated_rates(negotiable: Quoting) -> None:
    """Vendor B quoted higher and negotiated lower: L1 is the rate the company can
    actually buy at now, not the one first offered (BR-305 with BR-313)."""
    before = {q["vendor_org_id"]: q["rank"] for q in negotiable.comparison().json()["quotes"]}
    assert before[str(negotiable.vendor_a.org_id)] == 1

    _negotiated(
        {
            str(negotiable.vendor_a.org_id): {
                "basic_rate_paise": 39_000,
                "landed_rate_paise": 39_000,
            },
            str(negotiable.vendor_b.org_id): {
                "basic_rate_paise": 36_000,
                "landed_rate_paise": 36_000,
            },
        }
    )

    after = {q["vendor_org_id"]: q["rank"] for q in negotiable.comparison().json()["quotes"]}

    assert after[str(negotiable.vendor_b.org_id)] == 1
    assert after[str(negotiable.vendor_a.org_id)] == 2


def test_the_figures_follow_the_rate_so_the_row_still_adds_up(negotiable: Quoting) -> None:
    _negotiated(
        {
            str(negotiable.vendor_a.org_id): {
                "basic_rate_paise": 39_000,
                "landed_rate_paise": 39_000,
            }
        }
    )

    row = next(
        q
        for q in negotiable.comparison().json()["quotes"]
        if q["vendor_org_id"] == str(negotiable.vendor_a.org_id)
    )

    # 4000 bags at Rs 390, 18% GST
    assert row["landed_value_paise"] == 156_000_000
    assert row["gst_amount_paise"] == 28_080_000
    assert row["total_paise"] == 184_080_000


def test_a_vendor_who_was_not_shortlisted_keeps_the_rate_they_quoted(
    negotiable: Quoting,
) -> None:
    """`negotiated_rates` carries the shortlisted vendors only. The others are not
    rewritten and not hidden: their rate is what they offered, and the row says so."""
    _negotiated(
        {
            str(negotiable.vendor_b.org_id): {
                "basic_rate_paise": 36_000,
                "landed_rate_paise": 36_000,
            }
        }
    )

    body = negotiable.comparison().json()
    rows = {q["vendor_org_id"]: q for q in body["quotes"]}

    assert body["negotiated"] is True
    assert rows[str(negotiable.vendor_a.org_id)]["basic_rate_paise"] == 40_000
    assert rows[str(negotiable.vendor_a.org_id)]["negotiated"] is False
    assert rows[str(negotiable.vendor_b.org_id)]["negotiated"] is True


def test_the_award_is_judged_on_the_negotiated_ranking(negotiable: Quoting) -> None:
    """Vendor B is L1 after the negotiation, so awarding them needs no reason, and
    awarding vendor A - L1 before it - now does."""
    _negotiated(
        {
            str(negotiable.vendor_a.org_id): {
                "basic_rate_paise": 39_000,
                "landed_rate_paise": 39_000,
            },
            str(negotiable.vendor_b.org_id): {
                "basic_rate_paise": 36_000,
                "landed_rate_paise": 36_000,
            },
        }
    )
    negotiable.order_rule()
    quotes = {q["vendor_org_id"]: q["id"] for q in negotiable.comparison().json()["quotes"]}

    refused = negotiable.award(quotes[str(negotiable.vendor_a.org_id)])
    assert refused.status_code == 409
    assert "L1" in refused.json()["detail"]

    awarded = negotiable.award(quotes[str(negotiable.vendor_b.org_id)])
    assert awarded.status_code == 201, awarded.text
    assert awarded.json()["awarded_rank"] == 1


def test_the_purchase_order_is_raised_at_the_negotiated_rate(negotiable: Quoting) -> None:
    """The one that reaches the vendor: what `purchase_orders` reads to write the PO."""
    _negotiated(
        {
            str(negotiable.vendor_a.org_id): {
                "basic_rate_paise": 39_000,
                "landed_rate_paise": 39_000,
            }
        }
    )
    negotiable.order_rule()
    quotes = {q["vendor_org_id"]: q["id"] for q in negotiable.comparison().json()["quotes"]}
    awarded = negotiable.award(
        quotes[str(negotiable.vendor_a.org_id)], reason="agreed in the negotiation"
    ).json()
    negotiable.decide(awarded["approval_id"])

    with tenant_session(org_id=negotiable.ready.buyer.org_id, org_kind=OrgKind.BUYER) as db:
        award = public.approved_award(db, uuid.UUID(awarded["approval_id"]))

    assert award is not None
    assert award["basic_rate_paise"] == 39_000
    assert award["landed_value_paise"] == 156_000_000
    assert award["total_paise"] == 184_080_000
