"""Negotiation & Reverse Auction (screen 16): the shortlist and its two approvals (BR-310),
one round at a time (BR-312), sealed re-quotes and reverse auctions, a vendor sees only its
own rank and never the internal target (BR-311), lower-only bids, the company's minimum drop
and last-minute extension, deadlines, finalise with the negotiated rates (BR-313), cancel,
and who may do what.

Real vendors quote on a real released RFQ (`tests.test_quotations.Quoting`): 4000 bags,
vendor A at Rs 400.00 a bag with no freight (landed Rs 400.00), vendor B at Rs 405.00 with
Rs 4,000 freight (landed Rs 406.00).
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind
from app.modules.negotiation import public
from tests.access_harness import Acx
from tests.conftest import Org
from tests.test_quotations import Quoting
from tests.test_rfq import API

NEG = f"{API}/negotiations"


class Negotiating:
    def __init__(self, acx: Acx) -> None:
        self.acx = acx
        self.q = Quoting(acx)
        self.b = self.q.ready.buyer
        self.admin = self.q.h
        acx.world.entitle(Org(self.b.org_id, OrgKind.BUYER), "negotiation.core")
        assert self.q.quote(self.q.vendor_a).status_code == 201
        assert (
            self.q.quote(self.q.vendor_b, basic_rate_paise=40500, freight_paise=400_000).status_code
            == 201
        )
        self.a, self.v_b = self.q.vendor_a, self.q.vendor_b
        self.vendors = [str(self.a.org_id), str(self.v_b.org_id)]
        self.pm = self.member("procurement_manager")
        self.po = self.member("procurement_officer")
        self.eh = self.member("engineering_head")

    def member(self, role: str) -> dict[str, str]:
        """A person with the role who is on the RFQ's project (project scope)."""
        uid, headers = self.acx.member(self.b, role)
        joined = self.acx.client.post(
            f"{API}/projects/{self.q.ready.project_id}/team",
            json={"user_id": str(uid), "project_role": role},
            headers=self.admin,
        )
        assert joined.status_code == 204, joined.text
        return headers

    def post(self, path: str, body: Any = None, h: dict[str, str] | None = None) -> Any:
        return self.acx.client.post(f"{NEG}{path}", json=body or {}, headers=h or self.admin)

    def get(self, path: str = "", h: dict[str, str] | None = None) -> Any:
        return self.acx.client.get(f"{NEG}{path}", headers=h or self.admin)

    def propose(self) -> str:
        r = self.post("", {"rfq_id": self.q.rfq_id, "vendor_org_ids": self.vendors}, self.po)
        assert r.status_code == 201, r.text
        return str(r.json()["id"])

    def opened(self) -> str:
        nid = self.propose()
        assert self.post(f"/{nid}/approve-technical", h=self.eh).status_code == 200
        r = self.post(f"/{nid}/approve-commercial", h=self.pm)
        assert r.status_code == 200 and r.json()["status"] == "open", r.text
        return nid

    def round(self, nid: str, kind: str = "sealed", **over: Any) -> Any:
        body = {"kind": kind, "deadline_hours": 24, "vendor_org_ids": self.vendors}
        body.update(over)
        return self.post(f"/{nid}/rounds", body, self.pm)

    def requests(self, vendor: Any) -> list[dict[str, Any]]:
        r = self.acx.client.get(f"{NEG}/me/requests", headers=vendor.h)
        assert r.status_code == 200, r.text
        return list(r.json()["requests"])

    def bid(self, vendor: Any, rate: int, round_id: str | None = None) -> Any:
        rid = round_id or self.requests(vendor)[0]["round_id"]
        return self.acx.client.post(
            f"{NEG}/me/rounds/{rid}/bid", json={"basic_rate_paise": rate}, headers=vendor.h
        )


@pytest.fixture
def n(acx: Acx) -> Negotiating:
    return Negotiating(acx)


def _events(org_id: uuid.UUID, kind: str) -> list[dict[str, Any]]:
    with owner_engine().connect() as conn:
        rows = conn.execute(
            text("SELECT payload FROM outbox_events WHERE org_id = :o AND event_type = :t"),
            {"o": org_id, "t": kind},
        ).all()
    return [r.payload for r in rows]


def _move_deadline(round_id: str, seconds: int) -> None:
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE negotiation_rounds SET deadline_at = now() + make_interval(secs => :s)"
                " WHERE id = :i"
            ),
            {"i": round_id, "s": seconds},
        )


# -- shortlist and approvals ------------------------------------------------------------------


def test_the_shortlist_is_suggested_from_the_quotes(n: Negotiating) -> None:
    s = n.get(f"/rfqs/{n.q.rfq_id}/suggestion").json()
    assert s["can_start"] is True
    assert [(q["rank"], q["landed_rate_paise"], q["suggested"]) for q in s["quotes"]] == [
        (1, 40000, True),
        (2, 40600, True),  # 1.5 % above L1, compliant: pre-selected
    ]


def test_the_shortlist_needs_engineering_and_procurement_two_different_people(
    n: Negotiating,
) -> None:
    one = n.post("", {"rfq_id": n.q.rfq_id, "vendor_org_ids": n.vendors[:1]}, n.po)
    assert one.status_code == 422  # at least two vendors (BR-310)
    nid = n.propose()
    view = n.get(f"/{nid}").json()
    assert view["status"] == "shortlist_pending" and view["can"]["start_round"] is False
    assert n.round(nid).status_code == 409  # not before both approvals
    assert n.post(f"/{nid}/approve-commercial", h=n.eh).status_code == 403  # Engineering
    assert n.post(f"/{nid}/approve-technical", h=n.admin).status_code == 200
    # the Super Admin gave the technical OK, so cannot also give the commercial one (W5)
    assert n.post(f"/{nid}/approve-commercial", h=n.admin).status_code == 409
    r = n.post(f"/{nid}/approve-commercial", h=n.pm)
    assert r.status_code == 200 and r.json()["status"] == "open"
    assert n.post("", {"rfq_id": n.q.rfq_id, "vendor_org_ids": n.vendors}, n.po).status_code == 409
    [event] = _events(n.b.org_id, "negotiation.shortlist_proposed")
    assert event["awaiting_approval"] is True


def test_the_simple_flow_skips_the_shortlist_approvals(n: Negotiating, acx: Acx) -> None:
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO organisation_settings (org_id, business_model)"
                " VALUES (:o, 'epc') ON CONFLICT (org_id) DO NOTHING"
            ),
            {"o": n.b.org_id},
        )
    r = acx.client.post(f"{API}/organisation/rule-preset", json={"code": "simple"}, headers=n.admin)
    assert r.status_code == 200, r.text
    view = n.get(f"/{n.propose()}").json()
    assert view["status"] == "open" and view["approvals"]["skipped"] is True


# -- rounds -----------------------------------------------------------------------------------


def test_a_sealed_round_takes_lower_rates_privately_and_hides_the_target(
    n: Negotiating, acx: Acx
) -> None:
    nid = n.opened()
    r = n.round(nid, target_note="Target landed at most Rs 395")
    assert r.status_code == 201, r.text
    assert n.round(nid).status_code == 409  # one round at a time (BR-312)

    [req] = n.requests(n.a)
    assert (req["kind"], req["open"], req["my_rank"], req["my_current_basic_rate_paise"]) == (
        "sealed",
        True,
        None,  # a sealed round shows no position
        40000,
    )
    assert "target" not in str(req).lower()  # BR-311
    assert n.bid(n.a, 40000).status_code == 409  # must be lower than the current rate
    ok = n.bid(n.a, 39000)
    assert ok.status_code == 200 and ok.json()["my_current_basic_rate_paise"] == 39000
    assert n.bid(n.a, 39500).status_code == 409  # lower than its own last bid

    stranger_round = req["round_id"]
    ceo = n.member("ceo")
    view = n.get(f"/{nid}", ceo).json()
    assert view["rounds"][0]["target_note"] is None  # the CEO only views
    assert n.get(f"/{nid}", n.pm).json()["rounds"][0]["target_note"].startswith("Target")
    a_row = next(s for s in view["shortlist"] if s["vendor_org_id"] == str(n.a.org_id))
    assert a_row["rounds"][0]["bid"] == {"basic_rate_paise": 39000, "landed_rate_paise": 39000}
    assert a_row["reduction_bp"] == 250  # from Rs 400 to Rs 390
    [started] = _events(n.b.org_id, "negotiation.round_started")
    assert started["round_no"] == 1 and "target_note" not in started

    from tests.vendor_helpers import register

    outsider = register(acx)
    assert n.bid(outsider, 1000, stranger_round).status_code == 404


def test_in_an_auction_a_vendor_sees_only_its_own_rank(n: Negotiating) -> None:
    nid = n.opened()
    assert n.round(nid, "auction", deadline_hours=1).status_code == 201
    assert n.requests(n.v_b)[0]["my_rank"] == 2  # Rs 406 landed against Rs 400
    # Rs 389 + Rs 1 freight a bag = Rs 390 landed: now the lowest
    r = n.bid(n.v_b, 38900)
    assert r.status_code == 200 and r.json()["my_rank"] == 1
    assert r.json()["my_current_landed_rate_paise"] == 39000
    assert n.requests(n.a)[0]["my_rank"] == 2
    assert "rate" not in str(n.requests(n.a)[0]).replace("_rate_paise", "")  # no other price


def test_the_companys_minimum_drop_and_last_minute_extension(n: Negotiating) -> None:
    assert (
        n.acx.client.put(f"{NEG}/settings", json={"min_drop_bp": 100}, headers=n.pm).status_code
        == 403
    )  # only the Super Admin by default
    s = n.acx.client.put(
        f"{NEG}/settings",
        json={"min_drop_bp": 100, "extend_minutes": 5, "extend_window_minutes": 5},
        headers=n.admin,
    )
    assert s.status_code == 200 and s.json()["min_drop_bp"] == 100
    nid = n.opened()
    assert n.round(nid, "auction", deadline_hours=1).status_code == 201
    too_little = n.bid(n.a, 39800)  # 0.5 % below Rs 400
    assert too_little.status_code == 409 and "1%" in too_little.json()["detail"].replace(
        ".00", ""
    ).replace(".0", "")
    rid = n.requests(n.a)[0]["round_id"]
    _move_deadline(rid, 120)
    assert n.bid(n.a, 39600).status_code == 200  # 1 % lower, in the last 2 minutes
    with owner_engine().connect() as conn:
        left = conn.scalar(
            text(
                "SELECT extract(epoch FROM deadline_at - now())"
                " FROM negotiation_rounds WHERE id = :i"
            ),
            {"i": rid},
        )
    assert left > 4 * 60  # extended to 5 minutes from the bid


def test_a_round_ends_at_its_deadline_and_the_next_can_start(n: Negotiating) -> None:
    nid = n.opened()
    assert n.round(nid).status_code == 201
    rid = n.requests(n.a)[0]["round_id"]
    _move_deadline(rid, -60)
    assert n.bid(n.a, 39000).status_code == 409  # closed
    assert n.requests(n.a)[0]["open"] is False
    assert n.round(nid, "auction").status_code == 201  # the old one no longer counts
    view = n.get(f"/{nid}").json()
    assert [r["open"] for r in view["rounds"]] == [False, True]
    assert n.post(f"/{nid}/rounds/close", h=n.pm).status_code == 200
    assert n.bid(n.a, 39000).status_code == 409


# -- result -----------------------------------------------------------------------------------


def test_finalising_records_the_rate_and_publishes_every_negotiated_rate(n: Negotiating) -> None:
    nid = n.opened()
    assert n.round(nid, "auction").status_code == 201
    assert n.bid(n.v_b, 38900).status_code == 200
    assert n.bid(n.a, 39500).status_code == 200
    over = n.post(
        f"/{nid}/finalise", {"vendor_org_id": str(n.v_b.org_id), "basic_rate_paise": 39000}, n.pm
    )
    assert over.status_code == 409  # not above the vendor's latest offer
    r = n.post(
        f"/{nid}/finalise",
        {"vendor_org_id": str(n.v_b.org_id), "remarks": "Best landed after round 1"},
        n.pm,
    )
    assert r.status_code == 200, r.text
    final = r.json()["final"]
    assert (final["basic_rate_paise"], final["landed_rate_paise"]) == (38900, 39000)
    assert final["first_landed_rate_paise"] == 40600 and final["reduction_bp"] == 394
    assert final["saving_paise"] == (40600 - 39000) * 4000
    assert all(not x["open"] for x in r.json()["rounds"])  # the round was closed
    assert n.post(f"/{nid}/finalise", {"vendor_org_id": str(n.a.org_id)}, n.pm).status_code == 409

    [event] = _events(n.b.org_id, "negotiation.finalised")
    assert event["vendor_org_id"] == str(n.v_b.org_id) and event["landed_rate_paise"] == 39000
    assert event["rates"][str(n.a.org_id)]["basic_rate_paise"] == 39500
    with tenant_session(org_id=n.b.org_id, org_kind=OrgKind.BUYER) as db:
        rates = public.negotiated_rates(db, uuid.UUID(n.q.rfq_id))
        assert rates is not None and rates["landed_rate_paise"] == 39000
        assert public.in_negotiation(db, uuid.UUID(n.q.rfq_id)) is False
    counts = n.get().json()["counts"]
    assert counts["finalised"] == 1 and counts["negotiated_saving_paise"] == 1600 * 4000


def test_a_negotiation_can_be_cancelled_with_a_reason_and_started_again(n: Negotiating) -> None:
    nid = n.opened()
    with tenant_session(org_id=n.b.org_id, org_kind=OrgKind.BUYER) as db:
        assert public.in_negotiation(db, uuid.UUID(n.q.rfq_id)) is True
    assert n.post(f"/{nid}/cancel", {"reason": "no"}, n.pm).status_code == 409
    assert n.post(f"/{nid}/cancel", {"reason": "Specification changed"}, n.pm).status_code == 200
    assert n.get(f"/rfqs/{n.q.rfq_id}/suggestion").json()["can_start"] is True
    n.propose()


def test_an_awarded_rfq_cannot_be_negotiated(n: Negotiating) -> None:
    n.q.order_rule()
    assert n.q.award(n.q.rank(1)).status_code in (200, 201)
    s = n.get(f"/rfqs/{n.q.rfq_id}/suggestion").json()
    assert s["can_start"] is False and "awarded" in s["blocked_reason"]


# -- who may do what --------------------------------------------------------------------------


def test_who_may_see_propose_and_run(n: Negotiating, acx: Acx) -> None:
    ceo = n.member("ceo")
    store = n.member("store_manager")
    assert n.get(h=ceo).status_code == 200
    assert n.get(h=store).status_code == 403
    body = {"rfq_id": n.q.rfq_id, "vendor_org_ids": n.vendors}
    assert n.post("", body, ceo).status_code == 403
    nid = n.opened()
    assert n.round(nid).status_code == 201
    assert n.post(f"/{nid}/rounds/close", h=n.po).status_code == 403  # the Manager runs it
    assert n.acx.client.get(f"{NEG}/me/requests", headers=n.admin).status_code == 403
    other = acx.buyer()
    acx.world.entitle(Org(other.org_id, OrgKind.BUYER), "negotiation.core")
    assert n.get(f"/{nid}", other.admin).status_code in (403, 404)


def test_the_vendor_dashboard_shows_the_negotiation_requests(n: Negotiating) -> None:
    dash = n.acx.client.get(f"{API}/portal/dashboard", headers=n.a.h).json()
    assert dash["negotiation_requests"] == 0
    nid = n.opened()
    assert n.round(nid, "auction").status_code == 201
    dash = n.acx.client.get(f"{API}/portal/dashboard", headers=n.a.h).json()
    assert dash["negotiation_requests"] == 1
    [task] = [a for a in dash["action_required"] if a["kind"] == "negotiation_bid"]
    assert task["title"].endswith(n.get(f"/{nid}").json()["rfq_number"])
    assert "Reverse auction round 1" in task["detail"]
    assert n.bid(n.a, 39000).status_code == 200
    assert n.post(f"/{nid}/rounds/close", h=n.pm).status_code == 200
    dash = n.acx.client.get(f"{API}/portal/dashboard", headers=n.a.h).json()
    assert dash["negotiation_requests"] == 0


def test_the_analytics_funnel_counts_the_negotiation_stage(n: Negotiating) -> None:
    from tests.test_service_orders import licence

    licence(n.b, "reporting.insights")
    n.acx.world.entitle(Org(n.b.org_id, OrgKind.BUYER), "purchase_orders.core")

    def funnel() -> dict[str, int]:
        r = n.acx.client.get(f"{API}/reporting/analytics", headers=n.admin)
        assert r.status_code == 200, r.text
        a = r.json()
        assert "negotiation_stage" not in a["not_available"]
        return {f["stage"]: f["requisitions"] for f in a["funnel"]}

    assert funnel()["quotes_received"] == 1
    nid = n.opened()
    assert (funnel()["negotiation"], funnel()["quotes_received"]) == (1, 0)
    assert n.post(f"/{nid}/finalise", {"vendor_org_id": str(n.a.org_id)}, n.pm).status_code == 200
    assert funnel()["negotiation"] == 0


# -- QA fixes (2 Jan 2027): fairness and actions taken at the same moment ---------------------


def _together(*calls: Any) -> list[Any]:
    """Run the calls at the same moment, each on its own thread."""
    import threading

    gate = threading.Barrier(len(calls))
    out: list[Any] = [None] * len(calls)

    def run(i: int) -> None:
        gate.wait()
        try:
            out[i] = calls[i]()
        except Exception as exc:  # a server error surfaces here in the test client
            out[i] = exc

    threads = [threading.Thread(target=run, args=(i,)) for i in range(len(calls))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return [getattr(r, "status_code", repr(r)) for r in out]


def _deadline(round_id: str) -> Any:
    with owner_engine().connect() as conn:
        return conn.execute(
            text("SELECT deadline_at FROM negotiation_rounds WHERE id = :i"), {"i": round_id}
        ).scalar_one()


def test_a_last_minute_extension_never_ends_the_auction_earlier(n: Negotiating) -> None:
    """A 2-minute extension for bids in the last 10 minutes: a bid with 9 minutes left must
    not cut the auction to 2 minutes. One with 1 minute left still extends it."""
    settings = {"min_drop_bp": 0, "extend_minutes": 2, "extend_window_minutes": 10}
    assert n.acx.client.put(f"{NEG}/settings", json=settings, headers=n.admin).status_code == 200
    nid = n.opened()
    assert n.round(nid, "auction").status_code == 201
    rid = n.requests(n.a)[0]["round_id"]
    _move_deadline(rid, 9 * 60)
    before = _deadline(rid)
    assert n.bid(n.a, 39900, rid).status_code == 200
    assert _deadline(rid) == before  # nine minutes were left; still nine
    _move_deadline(rid, 60)
    before = _deadline(rid)
    assert n.bid(n.a, 39800, rid).status_code == 200
    assert _deadline(rid) > before  # one minute was left; now about two


def test_no_award_while_the_rfq_is_being_negotiated(n: Negotiating) -> None:
    nid = n.opened()
    assert n.round(nid, "auction").status_code == 201
    refused = n.q.award(n.q.rank(1))
    assert refused.status_code == 409 and "negotiat" in refused.json()["detail"]
    assert n.post(f"/{nid}/finalise", {"vendor_org_id": str(n.a.org_id)}, n.pm).status_code == 200
    assert n.q.award(n.q.rank(1)).status_code in (200, 201)  # after the result, as BR-313


def test_an_award_and_a_proposal_at_the_same_moment_never_both_go_through(
    n: Negotiating,
) -> None:
    body = {"rfq_id": n.q.rfq_id, "vendor_org_ids": n.vendors}
    first = n.q.rank(1)
    codes = _together(lambda: n.q.award(first), lambda: n.post("", body, n.po))
    assert sorted(c if c != 200 else 201 for c in codes) == [201, 409], codes


def test_one_person_cannot_give_both_approvals_even_at_the_same_moment(n: Negotiating) -> None:
    nid = n.propose()
    codes = _together(
        lambda: n.post(f"/{nid}/approve-technical", h=n.admin),  # holds both permissions
        lambda: n.post(f"/{nid}/approve-commercial", h=n.admin),
    )
    assert sorted(codes) == [200, 409], codes
    view = n.get(f"/{nid}").json()
    assert view["status"] == "shortlist_pending"
    assert [view["approvals"]["technical_by"], view["approvals"]["commercial_by"]].count(None) == 1


def test_two_engineers_approving_at_once_are_not_both_recorded(n: Negotiating) -> None:
    nid = n.propose()
    other = n.member("engineering_head")
    codes = _together(
        lambda: n.post(f"/{nid}/approve-technical", h=n.eh),
        lambda: n.post(f"/{nid}/approve-technical", h=other),
    )
    assert sorted(codes) == [200, 409], codes
    with owner_engine().connect() as conn:
        given = conn.execute(
            text(
                "SELECT count(*) FROM audit_events WHERE subject_id = :i"
                " AND action = 'negotiation.technical_approved'"
            ),
            {"i": nid},
        ).scalar_one()
    assert given == 1


def test_a_vendor_cannot_bid_once_the_company_switches_negotiation_off(n: Negotiating) -> None:
    nid = n.opened()
    assert n.round(nid, "auction").status_code == 201
    rid = n.requests(n.a)[0]["round_id"]
    n.acx.world.switch_off(Org(n.b.org_id, OrgKind.BUYER), "negotiation.core")
    r = n.bid(n.a, 39000, rid)
    assert r.status_code == 409 and r.json()["detail"] == "this round is closed"
    mine = n.acx.client.get(f"{NEG}/me/requests", headers=n.a.h).json()
    assert mine["awaiting_my_bid"] == 0 and mine["requests"][0]["open"] is False
    with owner_engine().connect() as conn:
        bids = conn.execute(
            text("SELECT count(*) FROM negotiation_bids WHERE round_id = :r"), {"r": rid}
        ).scalar_one()
    assert bids == 0


# -- QA fixes, smaller problems (2 Jan 2027) -------------------------------------------------


def _audit_rows(org_id: Any, action: str) -> list[Any]:
    with owner_engine().connect() as conn:
        return list(
            conn.execute(
                text(
                    "SELECT actor_user_id, actor_org_id, data FROM audit_events"
                    " WHERE org_id = :o AND action = :a ORDER BY id"
                ),
                {"o": org_id, "a": action},
            ).all()
        )


def test_two_rounds_started_at_the_same_moment_give_a_clear_refusal(n: Negotiating) -> None:
    nid = n.opened()
    codes = _together(lambda: n.round(nid, "auction"), lambda: n.round(nid, "sealed"))
    assert sorted(codes) == [201, 409], codes  # never a server error


def test_a_big_drop_is_asked_about_once_more(n: Negotiating) -> None:
    nid = n.opened()
    assert n.round(nid, "auction").status_code == 201
    rid = n.requests(n.a)[0]["round_id"]
    slip = n.bid(n.a, 1, rid)  # Rs 0.01 typed for Rs 399
    assert slip.status_code == 409 and "confirm the big drop" in slip.json()["detail"]
    assert n.requests(n.a)[0]["my_bids_in_round"] == 0  # nothing was stored
    assert n.bid(n.a, 34000, rid).status_code == 200  # 15 % below: no question asked
    sure = n.acx.client.post(
        f"{NEG}/me/rounds/{rid}/bid",
        json={"basic_rate_paise": 20000, "confirm_big_drop": True},
        headers=n.a.h,
    )
    assert sure.status_code == 200 and sure.json()["my_current_basic_rate_paise"] == 20000


def test_a_retry_of_a_bid_already_taken_is_answered_plainly(n: Negotiating) -> None:
    """The reply was lost on a bad connection and the vendor sends the same bid again."""
    nid = n.opened()
    assert n.round(nid, "auction").status_code == 201
    first = n.bid(n.a, 39800)
    assert first.status_code == 200 and first.json()["already_received"] is False
    again = n.bid(n.a, 39800)
    assert again.status_code == 200 and again.json()["already_received"] is True
    assert again.json()["my_bids_in_round"] == 1


def test_the_same_bid_clicked_five_times_at_once_is_stored_once(n: Negotiating) -> None:
    nid = n.opened()
    assert n.round(nid, "auction").status_code == 201
    rid = n.requests(n.a)[0]["round_id"]
    codes = _together(*[lambda: n.bid(n.a, 39800, rid) for _ in range(5)])
    assert codes == [200] * 5, codes
    assert n.requests(n.a)[0]["my_bids_in_round"] == 1


def test_every_bid_extension_and_expiry_is_in_the_audit_trail(n: Negotiating) -> None:
    settings = {"min_drop_bp": 0, "extend_minutes": 5, "extend_window_minutes": 5}
    assert n.acx.client.put(f"{NEG}/settings", json=settings, headers=n.admin).status_code == 200
    nid = n.opened()
    assert n.round(nid, "auction").status_code == 201
    rid = n.requests(n.a)[0]["round_id"]
    _move_deadline(rid, 60)
    old = _deadline(rid)
    assert n.bid(n.a, 39800, rid).status_code == 200

    [bid] = _audit_rows(n.b.org_id, "negotiation.bid_submitted")  # the buyer's own trail
    assert bid.actor_org_id == n.a.org_id and bid.actor_user_id is not None
    assert bid.data["round"] == 1 and bid.data["basic_rate_paise"] == 39800
    assert bid.data["landed_rate_paise"] == 39800
    [extended] = _audit_rows(n.b.org_id, "negotiation.round_extended")
    assert extended.data["from"].startswith(old.isoformat()[:19])
    assert extended.data["to"] > extended.data["from"]
    assert len(_audit_rows(n.a.org_id, "negotiation.bid_submitted")) == 1  # the vendor's

    _move_deadline(rid, -1)  # it runs out by itself
    n.get(f"/{nid}", n.pm)
    n.get(f"/{nid}", n.pm)  # looking twice records it once
    [expired] = _audit_rows(n.b.org_id, "negotiation.round_expired")
    assert expired.data["round"] == 1


def test_no_bid_is_stamped_after_the_round_was_closed(n: Negotiating) -> None:
    nid = n.opened()
    assert n.round(nid, "auction").status_code == 201
    rid = n.requests(n.a)[0]["round_id"]
    for rate in (39500, 39400, 39300):
        _together(lambda r=rate: n.bid(n.a, r, rid), lambda: n.post(f"/{nid}/rounds/close", h=n.pm))
        with owner_engine().connect() as conn:
            late = conn.execute(
                text(
                    "SELECT count(*) FROM negotiation_bids b JOIN negotiation_rounds r"
                    " ON r.id = b.round_id WHERE r.id = :r AND b.submitted_at > r.closed_at"
                ),
                {"r": rid},
            ).scalar_one()
        assert late == 0
        if n.get(f"/{nid}", n.pm).json()["can"]["close_round"] is False:
            break


def test_at_the_same_rate_the_vendor_that_reached_it_first_ranks_higher(n: Negotiating) -> None:
    nid = n.opened()
    assert n.round(nid, "auction").status_code == 201
    # A bids Rs 398.00 (landed 398.00); then B bids Rs 397.00 (+ Rs 1 freight = 398.00).
    assert n.bid(n.a, 39800).status_code == 200
    assert n.bid(n.v_b, 39700).status_code == 200
    assert (n.requests(n.a)[0]["my_rank"], n.requests(n.v_b)[0]["my_rank"]) == (1, 2)
    view = n.get(f"/{nid}", n.pm).json()
    ranks = {s["vendor_org_id"]: s["rank"] for s in view["shortlist"]}
    assert (ranks[str(n.a.org_id)], ranks[str(n.v_b.org_id)]) == (1, 2)
    # A goes lower, B matches it again: A still reached it first.
    assert n.bid(n.a, 39600).status_code == 200
    assert n.bid(n.v_b, 39500).status_code == 200
    assert (n.requests(n.a)[0]["my_rank"], n.requests(n.v_b)[0]["my_rank"]) == (1, 2)


def test_the_list_costs_the_same_queries_for_one_or_many_negotiations(n: Negotiating) -> None:
    from sqlalchemy import event

    from app.core.db import app_engine

    def queries() -> int:
        count = {"n": 0}

        def hook(*_: Any) -> None:
            count["n"] += 1

        event.listen(app_engine(), "before_cursor_execute", hook)
        try:
            assert n.get("", n.pm).status_code == 200
        finally:
            event.remove(app_engine(), "before_cursor_execute", hook)
        return count["n"]

    nid = n.opened()
    assert n.round(nid, "auction").status_code == 201
    one = queries()
    for _ in range(4):  # a cancelled negotiation may be followed by a new one
        assert n.post(f"/{nid}/cancel", {"reason": "start again"}, n.pm).status_code == 200
        nid = n.opened()
        assert n.round(nid, "sealed").status_code == 201
    listed = n.get("", n.pm).json()
    assert len(listed["negotiations"]) == 5
    assert queries() == one


# -- the company's own auction rules (founder questions, 2 Jan 2027) --------------------------


def _rules(n: Negotiating, **rules: Any) -> dict[str, Any]:
    r = n.acx.client.put(f"{NEG}/settings", json=rules, headers=n.admin)
    assert r.status_code == 200, r.text
    return dict(r.json())


def _set_status(n: Negotiating, vendor: Any, status: str) -> None:
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE buyer_vendor_relationships SET status = :s"
                " WHERE org_id = :b AND vendor_org_id = :v"
            ),
            {"s": status, "b": n.b.org_id, "v": vendor.org_id},
        )


def test_every_founder_question_has_a_default_a_company_can_change(n: Negotiating) -> None:
    rules = n.get("/settings").json()
    assert {k: rules[k] for k in rules if k != "updated_at"} == {
        "min_drop_bp": 0,
        "extend_minutes": 0,
        "extend_window_minutes": 0,
        "vendor_sees": "rank",
        "max_rounds": 0,
        "simple_skips_approvals": True,
        "target_visible_to": "propose_or_run",
        "confirm_drop_bp": 2000,
        "tie_rule": "first_reached",
    }
    # One rule changed leaves the others as they were.
    after = _rules(n, max_rounds=3)
    assert after["max_rounds"] == 3 and after["confirm_drop_bp"] == 2000
    bad = n.acx.client.put(f"{NEG}/settings", json={"vendor_sees": "all"}, headers=n.admin)
    assert bad.status_code == 422


def test_the_company_chooses_what_a_vendor_sees_in_an_auction(n: Negotiating) -> None:
    nid = n.opened()
    assert n.round(nid, "auction").status_code == 201
    assert n.requests(n.v_b)[0]["lowest_landed_rate_paise"] is None  # default: rank only
    _rules(n, vendor_sees="rank_and_lowest")
    mine = n.requests(n.v_b)[0]
    assert mine["my_rank"] == 2 and mine["lowest_landed_rate_paise"] == 40000  # never whose
    _rules(n, vendor_sees="nothing")
    mine = n.requests(n.v_b)[0]
    assert mine["my_rank"] is None and mine["lowest_landed_rate_paise"] is None


def test_the_company_can_limit_the_number_of_rounds(n: Negotiating) -> None:
    _rules(n, max_rounds=1)
    nid = n.opened()
    assert n.round(nid).status_code == 201
    assert n.post(f"/{nid}/rounds/close", h=n.pm).status_code == 200
    second = n.round(nid)
    assert second.status_code == 409 and "at most 1 rounds" in second.json()["detail"]


def test_the_company_decides_whether_the_simple_rules_skip_the_approvals(
    n: Negotiating, acx: Acx
) -> None:
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO organisation_settings (org_id, business_model)"
                " VALUES (:o, 'epc') ON CONFLICT (org_id) DO NOTHING"
            ),
            {"o": n.b.org_id},
        )
    r = acx.client.post(f"{API}/organisation/rule-preset", json={"code": "simple"}, headers=n.admin)
    assert r.status_code == 200, r.text
    _rules(n, simple_skips_approvals=False)
    view = n.get(f"/{n.propose()}").json()
    assert view["status"] == "shortlist_pending" and view["approvals"]["skipped"] is False


def test_the_company_decides_who_sees_the_internal_target(n: Negotiating) -> None:
    nid = n.opened()
    assert n.round(nid, target_note="aim for Rs 380").status_code == 201
    assert n.get(f"/{nid}", h=n.po).json()["rounds"][0]["target_note"] == "aim for Rs 380"
    _rules(n, target_visible_to="run_only")
    assert n.get(f"/{nid}", h=n.po).json()["rounds"][0]["target_note"] is None  # proposes only
    assert n.get(f"/{nid}", h=n.pm).json()["rounds"][0]["target_note"] == "aim for Rs 380"
    assert "380" not in str(n.requests(n.a))  # never a vendor, whatever the rule


def test_the_company_sets_how_big_a_drop_is_asked_about(n: Negotiating) -> None:
    _rules(n, confirm_drop_bp=1000)
    nid = n.opened()
    assert n.round(nid, "auction").status_code == 201
    assert n.requests(n.a)[0]["confirm_drop_bp"] == 1000
    asked = n.bid(n.a, 34000)  # 15 % below: now asked about
    assert asked.status_code == 409 and "confirm the big drop" in asked.json()["detail"]
    _rules(n, confirm_drop_bp=0)  # never ask
    assert n.bid(n.a, 1000).status_code == 200


def test_the_company_can_let_vendors_at_the_same_rate_share_the_rank(n: Negotiating) -> None:
    _rules(n, tie_rule="shared")
    nid = n.opened()
    assert n.round(nid, "auction").status_code == 201
    assert n.bid(n.v_b, 39900).status_code == 200  # Rs 399 + Rs 1 freight = Rs 400: a tie
    assert n.requests(n.a)[0]["my_rank"] == 1 and n.requests(n.v_b)[0]["my_rank"] == 1
    ranks = {v["vendor_org_id"]: v["rank"] for v in n.get(f"/{nid}").json()["shortlist"]}
    assert set(ranks.values()) == {1}


# -- a vendor the company does not approve now (2 Jan 2027) -----------------------------------


def test_the_dashboard_does_not_count_rounds_of_a_company_that_switched_off(
    n: Negotiating,
) -> None:
    nid = n.opened()
    assert n.round(nid, "auction").status_code == 201
    n.acx.world.switch_off(Org(n.b.org_id, OrgKind.BUYER), "negotiation.core")
    dash = n.acx.client.get(f"{API}/portal/dashboard", headers=n.a.h).json()
    assert dash["negotiation_requests"] == 0
    assert not [a for a in dash["action_required"] if a["kind"] == "negotiation_bid"]


def test_a_suspended_vendor_cannot_bid_and_is_told_why(n: Negotiating) -> None:
    nid = n.opened()
    assert n.round(nid, "auction").status_code == 201
    rid = n.requests(n.a)[0]["round_id"]
    _set_status(n, n.a, "suspended")
    r = n.bid(n.a, 39000, rid)
    assert r.status_code == 409 and "not approved you" in r.json()["detail"]
    mine = n.requests(n.a)[0]
    assert mine["open"] is False and mine["closed_reason"] == "not_approved"
    dash = n.acx.client.get(f"{API}/portal/dashboard", headers=n.a.h).json()
    assert dash["negotiation_requests"] == 0
    _set_status(n, n.a, "approved")  # reinstated: it may bid again
    assert n.bid(n.a, 39000, rid).status_code == 200


def test_a_suspended_vendor_is_not_invited_nor_chosen(n: Negotiating) -> None:
    nid = n.opened()
    _set_status(n, n.a, "suspended")
    invite = n.round(nid)
    assert invite.status_code == 409 and "approves now" in invite.json()["detail"]
    view = n.get(f"/{nid}").json()
    status = {v["vendor_org_id"]: v["vendor_status"] for v in view["shortlist"]}
    assert status[str(n.a.org_id)] == "suspended"
    chosen = n.post(f"/{nid}/finalise", {"vendor_org_id": str(n.a.org_id)}, n.pm)
    assert chosen.status_code == 409 and "not approved" in chosen.json()["detail"]
    assert n.get(f"/{nid}").json()["status"] == "open"  # nothing was closed or finalised


# -- on time: the timed job (2 Jan 2027) ------------------------------------------------------


def _run_job(n: Negotiating) -> Any:
    from app.modules.negotiation.jobs import JOB
    from app.platform.jobs.public import JobEnvelope, run_job

    return run_job(JobEnvelope(name=JOB, org_id=n.b.org_id))


def _nearly_over(round_id: str, minutes_left: int) -> None:
    """A 24-hour round that has only these minutes left."""
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE negotiation_rounds SET deadline_at = now() + make_interval(mins => :m),"
                " started_at = now() + make_interval(mins => :m) - interval '24 hours'"
                " WHERE id = :i"
            ),
            {"i": round_id, "m": minutes_left},
        )


def _closed_at(round_id: str) -> Any:
    with owner_engine().connect() as conn:
        return conn.execute(
            text("SELECT closed_at FROM negotiation_rounds WHERE id = :i"), {"i": round_id}
        ).scalar_one()


def test_a_round_past_its_deadline_is_closed_and_logged_by_the_job(n: Negotiating) -> None:
    from app.platform.jobs.public import scheduled

    assert {
        "name": "negotiation.rounds_on_time",
        "when": "every 5 min",
        "kind": "each_company",
    } in (scheduled())
    nid = n.opened()
    assert n.round(nid).status_code == 201
    rid = n.requests(n.a)[0]["round_id"]
    _move_deadline(rid, -60)
    assert _closed_at(rid) is None and _audit_rows(n.b.org_id, "negotiation.round_expired") == []
    _run_job(n)  # nobody opened the screen
    assert _closed_at(rid) is not None
    [row] = _audit_rows(n.b.org_id, "negotiation.round_expired")
    assert row.data["round"] == 1
    _run_job(n)
    assert len(_audit_rows(n.b.org_id, "negotiation.round_expired")) == 1  # once


def test_vendors_that_have_not_bid_are_reminded_once_before_the_round_closes(
    n: Negotiating,
) -> None:
    nid = n.opened()
    assert n.round(nid).status_code == 201
    rid = n.requests(n.a)[0]["round_id"]
    _run_job(n)
    assert _events(n.b.org_id, "negotiation.round_closing_soon") == []  # 24 hours left
    assert n.bid(n.a, 39000, rid).status_code == 200
    _nearly_over(rid, 3 * 60)  # three hours left: not yet
    _run_job(n)
    assert _events(n.b.org_id, "negotiation.round_closing_soon") == []
    _nearly_over(rid, 30)  # half an hour left
    _run_job(n)
    _run_job(n)
    [event] = _events(n.b.org_id, "negotiation.round_closing_soon")
    assert event["round_id"] == rid and event["vendor_org_ids"] == [str(n.v_b.org_id)]
    assert "rate" not in str(event).replace("_rate_paise", "") and "target" not in str(event)
    [row] = _audit_rows(n.b.org_id, "negotiation.round_reminded")
    assert row.data == {"round": 1, "vendors": 1}
