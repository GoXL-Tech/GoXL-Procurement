"""RFQ Management (screen 13): asking approved vendors for a rate.

The vendors here are real: registered, invited, accepted and approved through Aarya's
two-step flow, because the one rule this module must never get wrong is that an RFQ goes
only to vendors this company has approved (ADR-0004, contract X1).
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.core.db import owner_engine
from app.core.principal import OrgKind
from app.platform.relay.public import drain
from tests.access_harness import Acx, Buyer
from tests.conftest import Org
from tests.vendor_helpers import approved_relationship, register
from tests.vendor_helpers import buyer as licensed_buyer

API = "/api/v1"
SOON = (date.today() + timedelta(days=30)).isoformat()
DEADLINE = (date.today() + timedelta(days=10)).isoformat()
CAPS = ("materials.catalogue", "requisitions.core", "rfq.core")


class Ready:
    """A company with an approved vendor, a live project, a material and an approved
    requisition — everything an RFQ needs to exist."""

    def __init__(self, acx: Acx) -> None:
        self.acx = acx
        self.buyer, self.vendor, _ = approved_relationship(acx)
        self._entitle(self.buyer)
        self.h = self.buyer.admin
        self.project_id = self._project()
        self.item_id = self._material()
        self.raiser = self._member("engineer_in_charge")
        self.approver = self._member("project_manager")
        self._rule()
        self.requisition_id = self._approved_requisition()

    def _entitle(self, b: Buyer) -> None:
        self.acx.world.entitle(Org(b.org_id, OrgKind.BUYER), *CAPS)

    def _project(self) -> str:
        r = self.acx.client.post(
            f"{API}/projects",
            json={
                "code": f"EPC-{uuid.uuid4().hex[:6].upper()}",
                "name": "Dahej Utilities",
                "business_model": "epc",
                "state": "Gujarat",
            },
            headers=self.h,
        )
        assert r.status_code == 201, r.text
        project_id = r.json()["id"]
        self.acx.client.put(
            f"{API}/projects/{project_id}/departments",
            json={"departments": [{"name": "Civil", "capex_share_bp": 10000}]},
            headers=self.h,
        )
        self.acx.client.post(
            f"{API}/projects/{project_id}/status", json={"status": "active"}, headers=self.h
        )
        return str(project_id)

    def _material(self) -> str:
        item = self.acx.client.post(
            f"{API}/materials/items",
            json={
                "item_code": f"CEM-{uuid.uuid4().hex[:4]}",
                "description": "OPC 53 cement",
                "uom": "bag",
            },
            headers=self.h,
        )
        assert item.status_code == 201, item.text
        item_id = item.json()["id"]
        line = self.acx.client.put(
            f"{API}/materials/projects/{self.project_id}/items/{item_id}",
            json={"capex_rate_paise": 41050, "approved_qty": "10000"},
            headers=self.h,
        )
        assert line.status_code in (200, 201), line.text
        return str(item_id)

    def _member(self, role: str) -> dict[str, str]:
        uid, headers = self.acx.member(self.buyer, role)
        self.acx.client.put(
            f"{API}/access/users/{uid}/overrides",
            json={"grant": ["requisitions.raise", "requisitions.view", "materials.view"]},
            headers=self.h,
        )
        joined = self.acx.client.post(
            f"{API}/projects/{self.project_id}/team",
            json={"user_id": str(uid), "project_role": role},
            headers=self.h,
        )
        assert joined.status_code == 204, joined.text
        return headers

    def _rule(self) -> None:
        r = self.acx.client.put(
            f"{API}/approvals/rules/requisition",
            json={"bands": [{"up_to_paise": None, "steps": ["project_manager"]}]},
            headers=self.h,
        )
        assert r.status_code == 200, r.text

    def _approved_requisition(self) -> str:
        made = self.acx.client.post(
            f"{API}/requisitions",
            json={
                "project_id": self.project_id,
                "kind": "material",
                "item_id": self.item_id,
                "quantity": "4000",
                "required_by": SOON,
            },
            headers=self.raiser,
        )
        assert made.status_code == 201, made.text
        requisition_id = made.json()["id"]
        self.acx.client.post(
            f"{API}/requisitions/{requisition_id}/submit", json=None, headers=self.raiser
        )
        request_id = self.acx.client.get(
            f"{API}/requisitions/{requisition_id}", headers=self.h
        ).json()["approval_request_id"]
        decided = self.acx.client.post(
            f"{API}/approvals/{request_id}/approve", json={}, headers=self.approver
        )
        assert decided.status_code == 200, decided.text
        # The approval engine publishes; the relay delivers; requisitions moves. Driving it
        # by hand here would hide a break in that chain.
        drain()
        status = self.acx.client.get(f"{API}/requisitions/{requisition_id}", headers=self.h).json()[
            "status"
        ]
        assert status == "approved", status
        return str(requisition_id)

    def second_vendor(self) -> uuid.UUID:
        from tests.vendor_helpers import act, check, invite

        v = register(self.acx)
        rel = invite(self.acx, self.buyer, v)["id"]
        act(self.acx, v.h, f"vendors/me/relationships/{rel}/accept")
        check(self.acx, self.h, self.buyer, v, rel)
        act(self.acx, self.h, f"vendors/relationships/{rel}/approve")
        return v.org_id

    def create(self, **over: Any) -> Any:
        body = {
            "requisition_id": self.requisition_id,
            "vendor_org_ids": [str(self.vendor.org_id), str(self.second_vendor())],
            "quotation_deadline": DEADLINE,
        }
        body.update(over)
        return self.acx.client.post(f"{API}/rfq", json=body, headers=self.h)


@pytest.fixture
def ready(acx: Acx) -> Ready:
    return Ready(acx)


def test_an_rfq_copies_what_the_requisition_asked_for(ready: Ready) -> None:
    """A vendor quotes against what it was sent; a later edit upstream must not change it."""
    response = ready.create()

    assert response.status_code == 201, response.text
    rfq = response.json()
    assert rfq["number"].startswith("RFQ-")
    assert rfq["status"] == "draft"
    assert rfq["description"] == "OPC 53 cement"
    assert rfq["uom"] == "bag"
    assert rfq["quantity"] == "4000.000"
    assert len(rfq["vendors"]) == 2
    assert all(v["invited_at"] is None for v in rfq["vendors"]), "nothing is sent yet"


def test_an_rfq_goes_to_at_least_two_vendors(ready: Ready) -> None:
    refused = ready.create(vendor_org_ids=[str(ready.vendor.org_id)])

    assert refused.status_code == 422


def test_a_vendor_this_company_has_not_approved_is_refused(ready: Ready, acx: Acx) -> None:
    stranger = register(acx)  # registered, never invited by this company

    refused = ready.create(vendor_org_ids=[str(ready.vendor.org_id), str(stranger.org_id)])

    assert refused.status_code == 409
    assert "not approved" in refused.json()["detail"]


def test_a_requisition_that_is_not_approved_cannot_go_out(ready: Ready) -> None:
    with owner_engine().begin() as conn:
        conn.execute(
            text("UPDATE requisitions SET status = 'pending_approval' WHERE id = :r"),
            {"r": ready.requisition_id},
        )

    refused = ready.create()

    assert refused.status_code == 409
    assert "approved" in refused.json()["detail"]


def test_one_requisition_has_one_live_rfq(ready: Ready) -> None:
    assert ready.create().status_code == 201

    again = ready.create()

    assert again.status_code == 409
    assert "already has an RFQ" in again.json()["detail"]


def test_a_manager_releases_and_the_vendors_are_invited(ready: Ready) -> None:
    rfq = ready.create().json()

    released = ready.acx.client.post(f"{API}/rfq/{rfq['id']}/release", json={}, headers=ready.h)

    assert released.status_code == 200, released.text
    body = released.json()
    assert body["status"] == "open"
    assert body["released_at"] is not None
    assert all(v["invited_at"] is not None for v in body["vendors"])


def test_an_officer_cannot_release_and_hands_it_to_a_manager(ready: Ready) -> None:
    """The founder's release rule (JM p.24)."""
    rfq = ready.create().json()
    officer_id, officer = ready.acx.member(ready.buyer, "procurement_officer")
    granted = ready.acx.client.put(
        f"{API}/access/users/{officer_id}/overrides",
        # A procurement officer works across projects, so they hold rfq.view_all rather
        # than being a member of each one.
        json={"grant": ["rfq.view", "rfq.view_all", "rfq.create"]},
        headers=ready.h,
    )
    assert granted.status_code == 204, granted.text

    # An Officer who may create an RFQ still may not send it: the refusal is about
    # releasing, not about having no rights at all.
    assert ready.acx.client.get(f"{API}/rfq/{rfq['id']}", headers=officer).status_code == 200
    refused = ready.acx.client.post(f"{API}/rfq/{rfq['id']}/release", json={}, headers=officer)
    assert refused.status_code == 403

    handed = ready.acx.client.post(f"{API}/rfq/{rfq['id']}/submit", json=None, headers=ready.h)
    assert handed.status_code == 200
    assert handed.json()["status"] == "pending_release"

    released = ready.acx.client.post(f"{API}/rfq/{rfq['id']}/release", json={}, headers=ready.h)
    assert released.status_code == 200 and released.json()["status"] == "open"


def test_a_vendor_suspended_after_being_added_does_not_receive_it(ready: Ready) -> None:
    """Eligibility is asked again at release, not only when the vendor was added."""
    rfq = ready.create().json()
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE buyer_vendor_relationships SET status = 'suspended'"
                " WHERE org_id = :o AND vendor_org_id = :v"
            ),
            {"o": ready.buyer.org_id, "v": ready.vendor.org_id},
        )

    refused = ready.acx.client.post(f"{API}/rfq/{rfq['id']}/release", json={}, headers=ready.h)

    assert refused.status_code == 409
    assert (
        ready.acx.client.get(f"{API}/rfq/{rfq['id']}", headers=ready.h).json()["status"] == "draft"
    ), "nothing went out"


def test_an_rfq_needs_a_deadline_to_go_out(ready: Ready) -> None:
    rfq = ready.create(quotation_deadline=None).json()

    refused = ready.acx.client.post(f"{API}/rfq/{rfq['id']}/release", json={}, headers=ready.h)

    assert refused.status_code == 409
    assert "deadline" in refused.json()["detail"]


def test_a_deadline_in_the_past_is_refused(ready: Ready) -> None:
    rfq = ready.create().json()

    refused = ready.acx.client.post(
        f"{API}/rfq/{rfq['id']}/release",
        json={"quotation_deadline": (date.today() - timedelta(days=1)).isoformat()},
        headers=ready.h,
    )

    assert refused.status_code == 409


def test_the_queue_holds_approved_requisitions_without_an_rfq(ready: Ready) -> None:
    before = ready.acx.client.get(f"{API}/rfq/queue", headers=ready.h).json()
    assert [r["id"] for r in before] == [ready.requisition_id]

    ready.create()

    after = ready.acx.client.get(f"{API}/rfq/queue", headers=ready.h).json()
    assert after == [], "a requisition with a live RFQ has left the queue"


def test_the_counts_feed_the_four_boxes(ready: Ready) -> None:
    rfq = ready.create().json()
    ready.acx.client.post(f"{API}/rfq/{rfq['id']}/release", json={}, headers=ready.h)

    counts = ready.acx.client.get(f"{API}/rfq/counts", headers=ready.h).json()

    assert counts["awaiting_rfq"] == 0
    assert counts["open"] == 1
    assert counts["pending_release"] == 0
    elsewhere = ready.acx.client.get(
        f"{API}/rfq/counts",
        params={"project_id": "00000000-0000-0000-0000-000000000001"},
        headers=ready.h,
    ).json()
    assert elsewhere["open"] == 0, "another project has no RFQ"


def test_suggested_vendors_say_why_they_matched(ready: Ready) -> None:
    suggested = ready.acx.client.get(
        f"{API}/rfq/suggested-vendors/{ready.requisition_id}", headers=ready.h
    )

    assert suggested.status_code == 200, suggested.text
    rows = suggested.json()
    assert any(r["vendor_org_id"] == str(ready.vendor.org_id) for r in rows)
    assert all(r["why"] for r in rows)


def test_an_open_rfq_can_be_chased_and_closed(ready: Ready) -> None:
    rfq = ready.create().json()
    ready.acx.client.post(f"{API}/rfq/{rfq['id']}/release", json={}, headers=ready.h)

    reminded = ready.acx.client.post(f"{API}/rfq/{rfq['id']}/remind", json=None, headers=ready.h)
    assert reminded.status_code == 200
    assert all(v["reminded_at"] for v in reminded.json()["vendors"])

    closed = ready.acx.client.post(
        f"{API}/rfq/{rfq['id']}/close", json={"reason": "awarded"}, headers=ready.h
    )
    assert closed.status_code == 200 and closed.json()["status"] == "closed"


def test_closing_a_draft_cancels_it_and_frees_the_requisition(ready: Ready) -> None:
    rfq = ready.create().json()

    cancelled = ready.acx.client.post(f"{API}/rfq/{rfq['id']}/close", json={}, headers=ready.h)

    assert cancelled.json()["status"] == "cancelled"
    queue = ready.acx.client.get(f"{API}/rfq/queue", headers=ready.h).json()
    assert [r["id"] for r in queue] == [ready.requisition_id], "it may be asked again"


def test_one_company_cannot_see_anothers_rfqs(ready: Ready, acx: Acx) -> None:
    ready.create()
    other = licensed_buyer(acx)
    acx.world.entitle(Org(other.org_id, OrgKind.BUYER), *CAPS)

    assert acx.client.get(f"{API}/rfq", headers=other.admin).json() == []


def test_without_the_licence_the_module_is_not_there(acx: Acx) -> None:
    b = licensed_buyer(acx)  # vendors only; rfq.core withheld

    assert acx.client.get(f"{API}/rfq", headers=b.admin).status_code == 404


# -- the Negotiation stage (Negotiation & Reverse Auction) -------------------------------------


def _stage(answer: bool | None, *, wired: bool = True) -> None:
    """Stand in for Negotiation, which the composition root wires when a company has
    licensed it."""
    from app.modules.rfq.public import register_stage

    register_stage((lambda db, rfq_id: answer) if wired else None)


@pytest.fixture
def staged(ready: Ready) -> Any:
    yield ready
    _stage(None, wired=False)


def test_an_rfq_shows_no_stage_where_nobody_can_be_asked(staged: Ready) -> None:
    """No Negotiation licence is not the same as "not in a negotiation", so the screen is
    told nothing rather than told something false."""
    _stage(None, wired=False)
    rfq_id = staged.create().json()["id"]

    one = staged.acx.client.get(f"{API}/rfq/{rfq_id}", headers=staged.h).json()

    assert one["in_negotiation"] is None


def test_an_rfq_being_negotiated_says_so(staged: Ready) -> None:
    _stage(True)
    rfq_id = staged.create().json()["id"]

    one = staged.acx.client.get(f"{API}/rfq/{rfq_id}", headers=staged.h).json()

    assert one["in_negotiation"] is True


def test_the_queue_carries_the_stage_too(staged: Ready) -> None:
    _stage(False)
    assert staged.create().status_code == 201

    listed = staged.acx.client.get(f"{API}/rfq", headers=staged.h).json()

    assert listed
    assert all(row["in_negotiation"] is False for row in listed)
