"""Tender & Project Plan (Y7, screen 5): documents read by people, conditions decided by them.

What these tests hold is the line between a suggestion and a decision:

* a condition a person types is theirs, recorded as accepted by them;
* a condition the gateway suggests arrives **pending**, and nothing accepts it but a person;
* correcting an AI wording keeps the model's own words, so the two can still be compared;
* an AI suggestion is rejected, never deleted, so the record keeps what a model said;
* the risk, comment and action a model suggests count for nothing until a person accepts them;
* with no provider configured, a reading produces nothing and says to enter the conditions
  by hand, which is the required behaviour and not a failure (AI hard rule 3);
* the team adds files and writes notes, and decides nothing.
"""

from __future__ import annotations

import io
import uuid
import zipfile
from typing import Any

import pytest
from sqlalchemy import text

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind
from app.integrations import ai
from app.modules.capex import tender
from app.platform.documents import public as documents
from tests.conftest import World
from tests.test_ai_gateway import Stub
from tests.test_parsing import pdf

API = "/api/v1/capex"
CAPS = ("capex.setup",)
REVIEWER = ("capex.tender.view", "capex.tender.review", "projects.view_all", "projects.manage")
READER = ("capex.tender.view", "projects.view_all")
TEAM = (*READER, "capex.tender.contribute")

PROJECT = {
    "code": "EPC-001",
    "name": "Dahej Utilities",
    "business_model": "epc",
    "client": "Gujarat Polymers",
    "contract_value_paise": 100_000_000_000,
    "duration_months": 18,
}


class Site:
    """One company with a project and a reviewer on it."""

    def __init__(self, world: World, *, permissions: tuple[str, ...] = REVIEWER) -> None:
        self.world = world
        self.org = world.org()
        world.entitle(self.org, *CAPS)
        self.headers = world.user(self.org, *permissions)
        admin = world.user(self.org, "projects.manage", "projects.view_all")
        created = world.client.post(
            "/api/v1/projects",
            json={**PROJECT, "code": f"EPC-{uuid.uuid4().hex[:6].upper()}"},
            headers=admin,
        )
        assert created.status_code == 201, created.text
        self.project_id = created.json()["id"]

    @property
    def base(self) -> str:
        return f"{API}/projects/{self.project_id}/tender"

    def upload(self, *, purpose: str = "tender", pages: list[str] | None = None) -> Any:
        return self.world.client.post(
            f"{self.base}/documents",
            data={"purpose": purpose},
            files={
                "file": (
                    "tender.pdf",
                    pdf(pages or ["Completion period: 18 months"]),
                    "application/pdf",
                )
            },
            headers=self.headers,
        )

    def add(self, **over: Any) -> Any:
        body = {
            "kind": "completion_period",
            "quoted_text": "The works shall be completed within 18 months of the LOI.",
        }
        body.update(over)
        return self.world.client.post(f"{self.base}/conditions", json=body, headers=self.headers)

    def conditions(self) -> list[dict[str, Any]]:
        response = self.world.client.get(f"{self.base}/conditions", headers=self.headers)
        assert response.status_code == 200, response.text
        return list(response.json())

    def overview(self) -> dict[str, Any]:
        response = self.world.client.get(self.base, headers=self.headers)
        assert response.status_code == 200, response.text
        return dict(response.json())


@pytest.fixture
def site(world: World) -> Site:
    return Site(world)


# -- the tender pack --------------------------------------------------------------------------


def test_a_tender_file_is_stored_and_registered_with_its_name(site: Site) -> None:
    added = site.upload()
    assert added.status_code == 201, added.text
    row = added.json()
    assert row["purpose"] == "tender"
    assert row["status"] == "received"
    assert row["filename"] == "tender.pdf"
    assert row["available"] is True
    assert row["reviewed_at"] is None

    listed = site.world.client.get(f"{site.base}/documents", headers=site.headers).json()
    assert [d["document_id"] for d in listed] == [row["document_id"]]


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("NIT & Instructions to Bidders.pdf", "notice"),
        ("Bill of Quantities Rev-B.xlsx", "boq"),
        ("General Conditions of Contract.pdf", "commercial"),
        ("SCC_final.pdf", "commercial"),
        ("Technical Specifications Vol-1.pdf", "technical"),
        ("Drawings Set Rev-C.zip", "drawings"),
        ("Addendum 01 to drawings.pdf", "addendum"),
        ("Approved Vendor List.pdf", "vendor_list"),
        ("Capex Approval Note.pdf", "approval"),
        ("Tender.pdf", "tender"),
        ("Scan 0012.pdf", "other"),
    ],
)
def test_the_kind_of_a_document_is_read_from_its_name(name: str, kind: str) -> None:
    assert tender.purpose_of(name) == kind


def test_a_file_needs_no_kind_and_keeps_its_name(site: Site) -> None:
    def send(name: str, data: bytes) -> Any:
        return site.world.client.post(
            f"{site.base}/documents", files={"file": (name, data)}, headers=site.headers
        )

    added = send("NIT & Instructions.pdf", pdf(["Notice"]))
    assert added.status_code == 201, added.text
    assert (added.json()["purpose"], added.json()["filename"]) == (
        "notice",
        "NIT & Instructions.pdf",
    )
    pack = io.BytesIO()
    with zipfile.ZipFile(pack, "w") as z:
        z.writestr("plan.dwg", b"lines")
    assert send("Drawings.zip", pack.getvalue()).json()["purpose"] == "drawings"
    refused = send("Conditions.zip.pdf", pack.getvalue())
    assert refused.status_code == 409, "a zip is taken only as drawings"


def test_only_a_person_can_say_a_file_has_been_read(site: Site) -> None:
    document_id = site.upload().json()["document_id"]
    marked = site.world.client.post(
        f"{site.base}/documents/{document_id}/reviewed", headers=site.headers
    )
    assert marked.status_code == 200, marked.text
    assert marked.json()["status"] == "reviewed"
    assert marked.json()["reviewed_at"] is not None
    assert marked.json()["reviewed_by"] == str(site.world.principal(site.headers).user_id)

    again = site.world.client.post(
        f"{site.base}/documents/{document_id}/reviewed", headers=site.headers
    )
    assert again.status_code == 409


def test_a_file_that_has_been_deleted_leaves_its_register_row_saying_so(site: Site) -> None:
    """A review that happened is not undone by a file going away: the row stays and says
    the file is no longer there, rather than vanishing from the pack."""
    document_id = site.upload().json()["document_id"]
    with tenant_session(org_id=site.org.id, org_kind=site.org.kind) as db:
        documents.soft_delete(db, uuid.UUID(document_id), owner_module="capex", actor=None)
    listed = site.world.client.get(f"{site.base}/documents", headers=site.headers).json()
    assert len(listed) == 1
    assert listed[0]["available"] is False
    assert listed[0]["filename"] is None


# -- conditions a person types ----------------------------------------------------------------


def test_a_condition_typed_by_a_person_is_theirs_and_carries_no_risk_rating(site: Site) -> None:
    """The ordinary path while no provider is configured. The person entering the clause is
    the reviewer, so it is accepted by them - and `risk` is empty, because nothing in this
    system rates a clause and a default of "medium" would be a fabricated assessment."""
    added = site.add()
    assert added.status_code == 201, added.text
    row = added.json()
    assert row["source"] == "manual"
    assert row["method"] == "manual"
    assert row["decision"] == "accepted"
    assert row["decided_by"] == str(site.world.principal(site.headers).user_id)
    assert row["ai_request_id"] is None
    assert row["ai_text"] is None
    assert row["risk"] is None
    assert row["note"] == ""


def test_a_kind_is_normalised_and_a_nonsense_kind_is_refused(site: Site) -> None:
    assert site.add(kind="Payment Terms").json()["kind"] == "payment_terms"
    assert site.add(kind="ld-25%").status_code == 409


def test_a_condition_needs_the_tender_s_own_wording(site: Site) -> None:
    """Three spaces are a length, not a clause."""
    assert site.add(quoted_text="   ").status_code == 409
    assert site.add(quoted_text="").status_code == 422


def test_a_person_rates_the_risk_and_writes_their_own_note(site: Site) -> None:
    condition_id = site.add().json()["id"]
    patched = site.world.client.patch(
        f"{site.base}/conditions/{condition_id}",
        json={"risk": "high", "note": "LD runs from the LOI, not from site handover."},
        headers=site.headers,
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["risk"] == "high"
    assert "site handover" in patched.json()["note"]
    assert (
        site.world.client.patch(
            f"{site.base}/conditions/{condition_id}", json={"risk": "severe"}, headers=site.headers
        ).status_code
        == 422
    )


def test_a_condition_somebody_typed_by_mistake_can_be_removed(site: Site) -> None:
    condition_id = site.add().json()["id"]
    removed = site.world.client.delete(
        f"{site.base}/conditions/{condition_id}", headers=site.headers
    )
    assert removed.status_code == 204
    assert site.conditions() == []


# -- asking the gateway -----------------------------------------------------------------------


def test_with_no_provider_a_reading_produces_nothing_and_says_to_type_them(site: Site) -> None:
    """The state today (D24). Nothing is recorded as a condition, the answer is labelled,
    and it says in words a screen can show that the values go in by hand."""
    ai.set_provider(ai.NoProvider())
    try:
        site.upload()
        asked = site.world.client.post(f"{site.base}/extract", headers=site.headers)
    finally:
        ai.set_provider(None)
    assert asked.status_code == 200, asked.text
    body = asked.json()
    assert body["provider"] == "none"
    assert body["status"] == "failed"
    assert body["conditions"] == []
    assert body["manual_entry_needed"] is True
    assert "by hand" in body["note"]
    assert site.conditions() == []


def test_a_reading_arrives_as_pending_suggestions_nobody_has_accepted(site: Site) -> None:
    provider = Stub(
        output={
            "conditions": [
                {"kind": "completion_period", "quoted_text": "18 (eighteen) months from LOI."},
                {
                    "kind": "liquidated_damages",
                    "quoted_text": "0.5% of the contract value per week of delay.",
                },
            ]
        }
    )
    ai.set_provider(provider)
    try:
        site.upload(pages=["Completion period: 18 months", "LD: 0.5% per week"])
        asked = site.world.client.post(f"{site.base}/extract", headers=site.headers)
    finally:
        ai.set_provider(None)
    assert asked.status_code == 200, asked.text
    body = asked.json()
    assert body["documents_read"] == 1
    assert body["manual_entry_needed"] is False
    assert body["method"] == "ai"
    assert body["simulated"] is False

    rows = site.conditions()
    assert [r["kind"] for r in rows] == ["completion_period", "liquidated_damages"]
    for row in rows:
        assert row["source"] == "ai"
        assert row["method"] == "ai"
        assert row["decision"] == "pending", "an extraction decides nothing"
        assert row["decided_by"] is None
        assert row["risk"] is None
        assert row["ai_request_id"] == body["request_id"]
        assert row["ai_text"] == row["quoted_text"]
        assert row["corrected"] is False

    # The tender text reached the provider as parsed data, with its page numbers.
    assert len(provider.calls) == 1
    assert provider.calls[0].documents[0].fragments[0][:2] == ("page", 1)


def test_what_a_model_says_about_a_condition_counts_once_a_person_accepts_it(site: Site) -> None:
    says = {"risk": "high", "comment": "Delay costs money.", "action": "Order early."}
    wording = {"kind": "liquidated_damages", "quoted_text": "0.5% per week."}
    ai.set_provider(Stub(simulated=True, output={"conditions": [{**wording, **says}]}))
    try:
        site.upload(purpose="commercial")
        site.upload(purpose="technical")
        read = site.world.client.post(f"{site.base}/extract", headers=site.headers).json()
    finally:
        ai.set_provider(None)
    assert read["documents_read"] == 1, "a specification states no contract conditions"
    row = site.conditions()[0]
    assert says.items() <= row.items()
    assert row["simulated"] is True and row["decision"] == "pending"
    assert _counts(site)[site.project_id]["high"] == 0

    site.world.client.patch(
        f"{site.base}/conditions/{row['id']}", json={"decision": "accepted"}, headers=site.headers
    )
    assert _counts(site)[site.project_id]["high"] == 1
    assert site.overview()["conditions"]["high_risk"] == 1


def test_correcting_an_ai_wording_keeps_what_the_model_said(site: Site) -> None:
    """The gateway holds the suggestion, this row holds the decision, and the correction
    loses neither: that comparison is the whole point of recording a review."""
    provider = Stub(
        output={"conditions": [{"kind": "completion_period", "quoted_text": "18 months."}]}
    )
    ai.set_provider(provider)
    try:
        site.upload()
        site.world.client.post(f"{site.base}/extract", headers=site.headers)
    finally:
        ai.set_provider(None)
    condition_id = site.conditions()[0]["id"]
    patched = site.world.client.patch(
        f"{site.base}/conditions/{condition_id}",
        json={
            "quoted_text": "18 (eighteen) calendar months from the date of the LOI.",
            "decision": "corrected",
            "risk": "high",
        },
        headers=site.headers,
    )
    assert patched.status_code == 200, patched.text
    row = patched.json()
    assert row["decision"] == "corrected"
    assert row["ai_text"] == "18 months."
    assert row["quoted_text"].startswith("18 (eighteen) calendar months")
    assert row["corrected"] is True
    assert row["decided_by"] == str(site.world.principal(site.headers).user_id)


def test_a_correction_needs_the_wording_it_was_corrected_to(site: Site) -> None:
    condition_id = site.add().json()["id"]
    refused = site.world.client.patch(
        f"{site.base}/conditions/{condition_id}",
        json={"decision": "corrected"},
        headers=site.headers,
    )
    assert refused.status_code == 409


def test_an_ai_suggestion_is_rejected_not_deleted(site: Site) -> None:
    provider = Stub(
        output={"conditions": [{"kind": "price_variation", "quoted_text": "Fixed price."}]}
    )
    ai.set_provider(provider)
    try:
        site.upload()
        site.world.client.post(f"{site.base}/extract", headers=site.headers)
    finally:
        ai.set_provider(None)
    condition_id = site.conditions()[0]["id"]
    assert (
        site.world.client.delete(
            f"{site.base}/conditions/{condition_id}", headers=site.headers
        ).status_code
        == 409
    )
    rejected = site.world.client.patch(
        f"{site.base}/conditions/{condition_id}",
        json={"decision": "rejected", "note": "Not in this tender."},
        headers=site.headers,
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["decision"] == "rejected"
    assert site.conditions()[0]["ai_text"] == "Fixed price.", "the record keeps what it said"


def test_a_reading_needs_a_tender_document(site: Site) -> None:
    refused = site.world.client.post(f"{site.base}/extract", headers=site.headers)
    assert refused.status_code == 409
    assert "tender document" in refused.json()["detail"]


def test_a_second_reading_waits_for_the_first_one_to_be_decided(site: Site) -> None:
    """Nothing silently replaces a suggestion nobody has looked at yet."""
    provider = Stub(
        output={"conditions": [{"kind": "defect_liability", "quoted_text": "12 months."}]}
    )
    ai.set_provider(provider)
    try:
        site.upload()
        assert (
            site.world.client.post(f"{site.base}/extract", headers=site.headers).status_code == 200
        )
        again = site.world.client.post(f"{site.base}/extract", headers=site.headers)
        assert again.status_code == 409
        assert "waiting for a" in again.json()["detail"]

        condition_id = site.conditions()[0]["id"]
        site.world.client.patch(
            f"{site.base}/conditions/{condition_id}",
            json={"decision": "accepted"},
            headers=site.headers,
        )
        assert (
            site.world.client.post(f"{site.base}/extract", headers=site.headers).status_code == 200
        )
    finally:
        ai.set_provider(None)


# -- the screen's header ----------------------------------------------------------------------


def test_the_overview_counts_what_is_there(site: Site) -> None:
    ai.set_provider(ai.NoProvider())
    try:
        site.upload()
        site.add()
        overview = site.overview()
    finally:
        ai.set_provider(None)
    assert overview["documents"] == {"total": 1, "reviewed": 0, "tender": 1}
    assert overview["conditions"]["total"] == 1
    assert overview["conditions"]["pending"] == 0
    assert overview["conditions"]["from_ai"] == 0
    assert overview["conditions"]["rated"] == 0

    assert overview["extraction"]["capability"] == "tender.extract_conditions.v1"
    assert overview["extraction"]["available"] is False
    assert overview["extraction"]["provider"] == "none"
    assert "by hand" in overview["extraction"]["note"]

    assert overview["not_available"] == []


def test_the_overview_carries_the_labels_of_the_provider_that_would_answer(site: Site) -> None:
    ai.set_provider(Stub(name="stub", simulated=True, model="stub-1"))
    try:
        overview = site.overview()
    finally:
        ai.set_provider(None)
    assert overview["extraction"]["available"] is True
    assert overview["extraction"]["provider"] == "stub"
    assert overview["extraction"]["simulated"] is True
    assert overview["extraction"]["method"] == "ai"


# -- who may do this -------------------------------------------------------------------------


def test_seeing_the_screen_is_not_reviewing_it(world: World) -> None:
    site = Site(world, permissions=READER)
    assert world.client.get(site.base, headers=site.headers).status_code == 200
    assert world.client.get(f"{site.base}/conditions", headers=site.headers).status_code == 200
    assert site.add().status_code == 403
    assert site.upload().status_code == 403
    assert world.client.post(f"{site.base}/extract", headers=site.headers).status_code == 403


def test_the_team_adds_files_and_notes_but_decides_nothing(world: World) -> None:
    site = Site(world)
    condition = f"{site.base}/conditions/{site.add().json()['id']}"
    site.headers = world.user(site.org, *TEAM)
    added = site.upload()
    assert added.status_code == 201, added.text
    paper = f"{site.base}/documents/{added.json()['document_id']}"
    call = world.client.request
    assert call("POST", f"{paper}/reviewed", headers=site.headers).json()["status"] == "reviewed"
    changed = call("PATCH", paper, json={"purpose": "technical"}, headers=site.headers)
    assert changed.json()["purpose"] == "technical"
    assert call("PATCH", paper, json={"purpose": "poem"}, headers=site.headers).status_code == 422
    noted = call("PUT", f"{condition}/note", json={"note": " Ask legal "}, headers=site.headers)
    assert noted.json()["note"] == "Ask legal"

    assert call("PATCH", condition, json={"risk": "low"}, headers=site.headers).status_code == 403
    assert call("DELETE", condition, headers=site.headers).status_code == 403
    assert site.add().status_code == 403
    assert call("POST", f"{site.base}/extract", headers=site.headers).status_code == 403

    only_reads = world.user(site.org, *READER)
    for method, url, body in (
        ("PUT", f"{condition}/note", {"note": "x"}),
        ("PATCH", paper, {"purpose": "boq"}),
        ("POST", f"{paper}/reviewed", None),
    ):
        assert call(method, url, json=body, headers=only_reads).status_code == 403


def test_a_note_or_a_new_kind_never_reaches_another_company(world: World) -> None:
    site = Site(world)
    condition = f"{site.base}/conditions/{site.add().json()['id']}"
    paper = f"{site.base}/documents/{site.upload().json()['document_id']}"
    stranger = Site(world).headers
    for method, url, body in (
        ("PUT", f"{condition}/note", {"note": "x"}),
        ("PATCH", paper, {"purpose": "boq"}),
    ):
        assert world.client.request(method, url, json=body, headers=stranger).status_code == 404


def test_the_setup_wizard_s_own_permission_does_not_open_this_screen(world: World) -> None:
    """Screen 5 is eight roles; the wizard behind `capex.manage` is the Super Admin's."""
    site = Site(world, permissions=("capex.manage", "capex.view", "projects.view_all"))
    assert world.client.get(site.base, headers=site.headers).status_code == 403


def test_a_vendor_company_has_no_tender_screen(world: World) -> None:
    site = Site(world)
    seller = world.org(kind=OrgKind.VENDOR)
    world.entitle(seller, *CAPS)
    headers = world.user(seller, *REVIEWER)
    assert world.client.get(site.base, headers=headers).status_code == 403


def test_another_company_s_project_is_not_there(world: World) -> None:
    mine = Site(world)
    mine.add()
    theirs = Site(world)
    assert (
        world.client.get(
            f"{API}/projects/{mine.project_id}/tender", headers=theirs.headers
        ).status_code
        == 404
    )
    assert theirs.conditions() == []


def test_a_company_without_the_licence_gets_nothing(site: Site) -> None:
    """404, not 403: an unlicensed module is not there at all (the house rule for
    entitlements), so a company cannot probe what it has not bought."""
    site.world.switch_off(site.org, "capex.setup")
    assert site.world.client.get(site.base, headers=site.headers).status_code == 404
    assert site.add().status_code == 404


# -- the record ------------------------------------------------------------------------------


def test_every_act_on_a_clause_is_in_the_history_log(site: Site) -> None:
    condition_id = site.add().json()["id"]
    site.world.client.patch(
        f"{site.base}/conditions/{condition_id}",
        json={"decision": "accepted", "risk": "medium"},
        headers=site.headers,
    )
    document_id = site.upload().json()["document_id"]
    site.world.client.post(f"{site.base}/documents/{document_id}/reviewed", headers=site.headers)
    with owner_engine().connect() as conn:
        actions = [
            r.action
            for r in conn.execute(
                text(
                    "SELECT action FROM audit_events WHERE org_id = :o"
                    " AND action LIKE 'capex.tender%' ORDER BY id"
                ),
                {"o": site.org.id},
            )
        ]
    assert actions == [
        "capex.tender_condition_added",
        "capex.tender_condition_decided",
        "capex.tender_document_added",
        "capex.tender_document_reviewed",
    ]


def test_the_conditions_of_one_project_do_not_leak_into_another(world: World) -> None:
    site = Site(world)
    site.add()
    other = world.client.post(
        "/api/v1/projects",
        json={**PROJECT, "code": f"MFG-{uuid.uuid4().hex[:6].upper()}"},
        headers=world.user(site.org, "projects.manage", "projects.view_all"),
    )
    assert other.status_code == 201, other.text
    listed = world.client.get(
        f"{API}/projects/{other.json()['id']}/tender/conditions", headers=site.headers
    )
    assert listed.status_code == 200
    assert listed.json() == []


def test_a_condition_of_another_project_cannot_be_patched_through_this_one(world: World) -> None:
    site = Site(world)
    condition_id = site.add().json()["id"]
    other = world.client.post(
        "/api/v1/projects",
        json={**PROJECT, "code": f"GEN-{uuid.uuid4().hex[:6].upper()}"},
        headers=world.user(site.org, "projects.manage", "projects.view_all"),
    )
    patched = world.client.patch(
        f"{API}/projects/{other.json()['id']}/tender/conditions/{condition_id}",
        json={"risk": "low"},
        headers=site.headers,
    )
    assert patched.status_code == 404


# -- the count the roll-up reads (capex.public.tender_risk_counts) ---------------------------


def _counts(site: Site) -> dict[str, dict[str, int]]:
    from app.modules.capex.public import tender_risk_counts

    with tenant_session(org_id=site.org.id, org_kind=OrgKind.BUYER) as db:
        return tender_risk_counts(db)


def test_a_project_with_no_conditions_has_no_count_at_all(site: Site) -> None:
    """Not a row of zeros: a dashboard that read one would say "no condition is high risk"
    about a tender nobody has looked at."""
    assert _counts(site) == {}


def test_the_count_is_of_the_ratings_people_gave(site: Site) -> None:
    rated = site.add().json()["id"]
    site.add(kind="price_variation", quoted_text="Rates are firm for the contract period.")
    site.world.client.patch(
        f"{site.base}/conditions/{rated}", json={"risk": "high"}, headers=site.headers
    )

    counts = _counts(site)[site.project_id]

    assert counts["high"] == 1
    assert counts["unrated"] == 1, "the condition nobody rated is counted as unrated"
    assert counts["medium"] == counts["low"] == 0
    assert counts["total"] == 2
    assert counts["pending"] == 0, "a condition a person typed is already decided"


def test_a_suggestion_nobody_has_decided_is_counted_as_waiting(site: Site) -> None:
    ai.set_provider(
        Stub(output={"conditions": [{"kind": "completion_period", "quoted_text": "18 months."}]})
    )
    try:
        site.upload()
        extracted = site.world.client.post(f"{site.base}/extract", headers=site.headers)
    finally:
        ai.set_provider(None)
    assert extracted.status_code == 200, extracted.text

    counts = _counts(site)[site.project_id]

    assert counts["pending"] == 1
    assert counts["unrated"] == 1, "this model gave no risk"


def test_another_companys_conditions_are_not_in_this_companys_count(
    world: World, site: Site
) -> None:
    other = Site(world)
    other.add()
    site.add()

    assert set(_counts(site)) == {site.project_id}
    assert set(_counts(other)) == {other.project_id}
