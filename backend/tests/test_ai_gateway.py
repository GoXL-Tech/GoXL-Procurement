"""AI Gateway (Y5): one door to any provider, and everything it says is a suggestion.

These tests hold the rules of `ai-architecture.md` rather than the mechanics of a provider:

* nothing is produced unless the asking module's capability is licensed;
* whatever a provider says is validated against the capability's schema before it is
  stored, so a schema failure or an invented key is a rejected result, not a widened record;
* a failure of any kind - no provider, a refusal, a crash, bad output - ends as a recorded
  `failed` request with a note that tells a person to enter the values by hand;
* every result is labelled with its provider, model, prompt version and `simulated`;
* what a model said is append-only, and the gateway writes no business record at all.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from typing import Any

import pytest
from pydantic import Field
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.config import (
    ConfigurationError,
    Environment,
    Settings,
    validate_for_environment,
)
from app.core.db import owner_engine, tenant_session
from app.core.errors import NotAvailable
from app.integrations import ai
from app.integrations.ai_fixtures import fixture_for
from app.platform.ai_gateway import capabilities, service
from app.platform.ai_gateway import public as gateway
from app.platform.documents import public as documents
from tests.conftest import Org, World
from tests.test_parsing import pdf

# A capability of the test-only reference module, so the document path can be exercised:
# `refmod` is the only module in a test build that declares a document purpose taking a PDF.
TEST_CAP = "refmod.read.v1"


class RefInputs(capabilities._Model):
    note: str | None = Field(default=None, max_length=100)


class RefOutput(capabilities._Model):
    value: str = Field(min_length=1, max_length=200)


@pytest.fixture
def refcap() -> Any:
    """Register a capability on the real registry for the duration of one test."""
    cap = capabilities.Capability(
        TEST_CAP,
        requires="refmod.basic",
        prompt_version="v1",
        inputs=RefInputs,
        output=RefOutput,
        description="Reference capability (tests only).",
    )
    capabilities.REGISTRY[TEST_CAP] = cap
    try:
        yield cap
    finally:
        capabilities.REGISTRY.pop(TEST_CAP, None)


@dataclass
class Stub:
    """A provider under the test's control. `calls` keeps what it was handed, which is how
    the tests check that document text reaches it as data and never as an instruction."""

    name: str = "stub"
    simulated: bool = False
    model: str = "stub-1"
    output: dict[str, Any] | None = None
    note: str = ""
    cost_micro: int = 0
    raises: Exception | None = None
    calls: list[ai.AiCall] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        self.calls = []

    def run(self, call: ai.AiCall) -> ai.ProviderOutput:
        self.calls.append(call)
        if self.raises is not None:
            raise self.raises
        return ai.ProviderOutput(
            self.output, note=self.note, cost_micro=self.cost_micro, confidences={"value": 0.9}
        )


@pytest.fixture
def stub() -> Any:
    provider = Stub(output={"value": "as written"})
    ai.set_provider(provider)
    try:
        yield provider
    finally:
        ai.set_provider(None)


def buyer(world: World, *capability_ids: str) -> Org:
    org = world.org()
    world.entitle(org, *capability_ids)
    return org


def ask(
    org: Org,
    capability: str = TEST_CAP,
    *,
    inputs: dict[str, Any] | None = None,
    document_ids: list[uuid.UUID] | None = None,
    user: uuid.UUID | None = None,
) -> service.AiRequestRef:
    with tenant_session(org_id=org.id, org_kind=org.kind) as db:
        return gateway.submit(
            db,
            capability=capability,
            org_id=org.id,
            requested_by=user or uuid.uuid4(),
            inputs=inputs or {},
            document_ids=document_ids,
        )


def work(org: Org, request_id: uuid.UUID) -> service.AiResult | None:
    with tenant_session(org_id=org.id, org_kind=org.kind) as db:
        return gateway.run(db, request_id)


def read(org: Org, request_id: uuid.UUID) -> service.AiResult | None:
    with tenant_session(org_id=org.id, org_kind=org.kind) as db:
        return gateway.result(db, request_id)


def audit(org_id: uuid.UUID) -> list[str]:
    with owner_engine().connect() as conn:
        return list(
            conn.execute(
                text("SELECT action FROM audit_events WHERE org_id = :o ORDER BY id"),
                {"o": org_id},
            ).scalars()
        )


# -- the catalogue ----------------------------------------------------------------------


def test_the_catalogue_names_a_capability_version_and_never_a_prompt() -> None:
    offered = {c["id"]: c for c in gateway.catalogue()}
    assert set(offered) == {
        "tender.extract_conditions.v1",
        "quotation.extract.v1",
        "invoice.extract.v1",
        "rfq.match_vendors.v1",
        "comparison.advise.v1",
        "purchase.explain_forecast.v1",
        "market.explain_forecast.v1",
        "company.summarise.v1",
        "assistant.choose.v1",
        "assistant.answer.v1",
    }
    for name, entry in offered.items():
        assert entry["method"] == "ai"
        # The tender prompt also asks for a risk, a comment and an action since its v2.
        assert entry["prompt_version"] == ("v2" if name.startswith("tender.") else "v1")
        # The prompt itself is never exposed, only the version it was recorded under.
        assert "prompt" not in entry
        assert entry["output_schema"]["additionalProperties"] is False


def test_every_capability_is_gated_by_a_real_capability_of_the_asking_module(
    world: World,
) -> None:
    """A platform module declares no capabilities of its own, so the gate has to be the
    asking module's. A typo here would be an AI capability nobody could ever reach - or
    worse, one with no licence check at all."""
    from app.core.registry_state import get_registry

    registry = get_registry()
    for cap in capabilities.REGISTRY.values():
        assert registry.module_of(cap.requires)


def test_nothing_recommends_a_vendor_or_returns_a_number() -> None:
    """Hard rules 1 and 2, held in the shapes themselves: AI never awards, and never
    produces a figure that could be stored as authoritative."""
    advice = capabilities.ComparisonAdvice.model_json_schema()["properties"]
    assert set(advice) == {"narrative", "considerations"}
    for model in (capabilities.QuotationLine, capabilities.InvoiceExtract):
        for name, field in model.model_json_schema()["properties"].items():
            kinds = field.get("anyOf", [field])
            assert all(k.get("type") in {"string", "null"} for k in kinds), name


def test_an_unknown_capability_is_a_programming_error(world: World) -> None:
    with pytest.raises(capabilities.UnknownCapability):
        ask(buyer(world), "tender.extract_conditions.v2")


# -- the licence gate -------------------------------------------------------------------


def test_a_company_that_has_not_licensed_the_asking_module_gets_nothing(
    world: World, refcap: Any
) -> None:
    with pytest.raises(NotAvailable):
        ask(buyer(world))  # entitled to nothing


def test_the_licence_is_checked_again_before_the_provider_is_called(
    world: World, refcap: Any, stub: Stub
) -> None:
    """A submitted request is not a promise. If the company's licence lapses between the ask
    and the worker's run, the provider is never called and the request fails with a reason."""
    org = buyer(world, "refmod.basic")
    ref = ask(org)
    world.switch_off(org, "refmod.basic")
    answered = work(org, ref.id)
    assert answered is not None
    assert answered.status == "failed"
    assert answered.output is None
    assert "no longer licensed" in answered.note
    assert stub.calls == []


def test_inputs_are_validated_before_anything_is_recorded(world: World, refcap: Any) -> None:
    org = buyer(world, "refmod.basic")
    with pytest.raises(service.InvalidRequest, match="do not fit"):
        ask(org, inputs={"note": "x" * 200})
    with pytest.raises(service.InvalidRequest, match="do not fit"):
        ask(org, inputs={"invented_key": 1})
    with owner_engine().connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM ai_requests WHERE org_id = :o"), {"o": org.id}
            ).scalar()
            == 0
        )


# -- what a request records -------------------------------------------------------------


def test_a_request_records_its_provenance_before_any_answer(
    world: World, refcap: Any, stub: Stub
) -> None:
    org = buyer(world, "refmod.basic")
    user = uuid.uuid4()
    ref = ask(org, inputs={"note": "hello"}, user=user)
    assert (ref.status, ref.provider, ref.model, ref.simulated) == (
        "queued",
        "stub",
        "stub-1",
        False,
    )
    assert ref.method == "ai"
    queued = read(org, ref.id)
    assert queued is not None
    assert (queued.status, queued.output, queued.confidences) == ("queued", None, {})
    with owner_engine().connect() as conn:
        row = conn.execute(
            text(
                "SELECT requires, prompt_version, requested_by, answered_at, cost_micro, inputs"
                " FROM ai_requests WHERE id = :id"
            ),
            {"id": ref.id},
        ).one()
    assert row.requires == "refmod.basic"
    assert row.prompt_version == "v1"
    assert row.requested_by == user
    assert row.answered_at is None and row.cost_micro == 0
    assert row.inputs == {"note": "hello"}
    assert "ai.requested" in audit(org.id)


def test_an_answer_is_stored_labelled_and_sourced(world: World, refcap: Any, stub: Stub) -> None:
    org = buyer(world, "refmod.basic")
    stub.cost_micro = 2500
    stub.note = "Read from page 1."
    ref = ask(org)
    answered = work(org, ref.id)
    assert answered is not None
    assert answered.status == "done"
    assert answered.output == {"value": "as written"}
    assert answered.confidences == {"value": 0.9}
    assert (answered.provider, answered.model, answered.simulated) == ("stub", "stub-1", False)
    assert answered.method == "ai"
    assert answered.cost_micro == 2500
    assert answered.latency_ms is not None and answered.latency_ms >= 0
    assert answered.note == "Read from page 1."
    assert "ai.answered" in audit(org.id)


def test_output_that_does_not_fit_the_capability_is_rejected_not_stored(
    world: World, refcap: Any, stub: Stub
) -> None:
    """The schema is the line between a provider and this system's records. A provider that
    invents a key, or leaves out a required one, produces a failed request - never a record
    with a field nobody declared."""
    org = buyer(world, "refmod.basic")
    for bad in ({"value": "ok", "recommended_vendor": "Acme"}, {}, {"value": ""}):
        stub.output = bad
        ref = ask(org)
        answered = work(org, ref.id)
        assert answered is not None
        assert answered.status == "failed"
        assert answered.output is None
        assert "did not fit" in answered.note and "by hand" in answered.note
    with owner_engine().connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM ai_results WHERE org_id = :o"), {"o": org.id}
            ).scalar()
            == 0
        )


def test_a_provider_that_crashes_is_an_outcome_not_an_exception(
    world: World, refcap: Any, stub: Stub
) -> None:
    org = buyer(world, "refmod.basic")
    stub.raises = RuntimeError("connection reset")
    ref = ask(org)
    answered = work(org, ref.id)
    assert answered is not None
    assert answered.status == "failed"
    assert "connection reset" in answered.note


def test_no_values_means_manual_entry_not_a_silent_default(
    world: World, refcap: Any, stub: Stub
) -> None:
    org = buyer(world, "refmod.basic")
    stub.output = None
    stub.note = ""
    ref = ask(org)
    answered = work(org, ref.id)
    assert answered is not None
    assert answered.status == "failed"
    assert answered.output is None
    assert "by hand" in answered.note


def test_running_the_same_request_twice_changes_nothing(
    world: World, refcap: Any, stub: Stub
) -> None:
    """A worker that retries - or two workers that pick up the same row - must not call the
    provider again, nor overwrite what was recorded the first time."""
    org = buyer(world, "refmod.basic")
    ref = ask(org)
    first = work(org, ref.id)
    again = work(org, ref.id)
    assert first is not None and again is not None
    assert (again.status, again.output) == (first.status, first.output)
    assert again.latency_ms == first.latency_ms
    assert len(stub.calls) == 1


def test_a_request_of_another_company_is_not_there(world: World, refcap: Any, stub: Stub) -> None:
    org = buyer(world, "refmod.basic")
    other = buyer(world, "refmod.basic")
    ref = ask(org)
    work(org, ref.id)
    assert read(other, ref.id) is None
    assert work(other, ref.id) is None
    assert read(org, ref.id) is not None


# -- documents --------------------------------------------------------------------------


def store_pdf(org: Org, pages: list[str], *, owner_module: str = "refmod") -> uuid.UUID:
    with tenant_session(org_id=org.id, org_kind=org.kind) as db:
        return documents.store(
            db,
            org_id=org.id,
            owner_module=owner_module,
            purpose="ref_attachment",
            filename="tender.pdf",
            data=pdf(pages),
            subject=("ref_item", "1"),
            uploaded_by=None,
        ).id


def test_document_text_reaches_the_provider_as_parsed_data(
    world: World, refcap: Any, stub: Stub
) -> None:
    """Deterministic parsing first, then the provider. The text arrives as `documents`, each
    fragment keeping its page number, so an extraction can point a reviewer at a page."""
    org = buyer(world, "refmod.basic")
    doc = store_pdf(org, ["Completion period: 18 months", "LD 0.5 percent"])
    ref = ask(org, document_ids=[doc])
    work(org, ref.id)
    (call,) = stub.calls
    assert call.capability == TEST_CAP and call.prompt_version == "v1"
    assert [d.document_id for d in call.documents] == [str(doc)]
    assert call.documents[0].filename == "tender.pdf"
    assert call.documents[0].fragments[0] == ("page", 1, "Completion period: 18 months")
    assert [f[1] for f in call.documents[0].fragments] == [1, 2]


def test_a_document_of_another_module_is_not_read(world: World, stub: Stub) -> None:
    """`read_bytes` serves only the owning module, and the owning module is derived from the
    capability's own gate. So a capability gated on one module cannot reach another module's
    files by naming a document id - which is the whole reason the gateway does not take an
    owner module from its caller."""
    org = buyer(world, "refmod.basic", "refdep.basic")
    refmod_file = store_pdf(org, ["Secret"])
    other = capabilities.Capability(
        "refdep.read.v1",
        requires="refdep.basic",
        prompt_version="v1",
        inputs=RefInputs,
        output=RefOutput,
        description="Reference capability of another module (tests only).",
    )
    capabilities.REGISTRY[other.id] = other
    try:
        ref = ask(org, other.id, document_ids=[refmod_file])
        work(org, ref.id)
    finally:
        capabilities.REGISTRY.pop(other.id, None)
    (call,) = stub.calls
    assert call.documents == ()


def test_a_scan_is_left_out_but_the_request_says_so(world: World, refcap: Any, stub: Stub) -> None:
    """A pack of five files is still read when one is a scan - and the request records which
    file was not read, because an extraction made from four documents must not look like one
    made from five."""
    org = buyer(world, "refmod.basic")
    scan = store_pdf(org, ["", ""])
    readable = store_pdf(org, ["Clause 1"])
    ref = ask(org, document_ids=[scan, readable])
    answered = work(org, ref.id)
    (call,) = stub.calls
    assert [d.document_id for d in call.documents] == [str(readable)]
    assert answered is not None and answered.status == "done"
    assert "About the documents" in answered.note
    assert "no text layer" in answered.note.lower()


def test_a_file_missing_from_storage_is_recorded_not_a_crash(
    world: World, refcap: Any, stub: Stub
) -> None:
    """The row says there is a document; the bytes are gone. That is a bad backup or a
    half-finished restore, and the honest answer is a result that names the file it could not
    read - not a traceback, and not an extraction that quietly ignored it."""
    import os

    from app.platform.documents.service import storage

    org = buyer(world, "refmod.basic")
    doc = store_pdf(org, ["Clause 1"])
    with owner_engine().connect() as conn:
        key = conn.execute(
            text("SELECT storage_key FROM documents WHERE id = :id"), {"id": doc}
        ).scalar_one()
    os.remove(os.path.join(storage().root, key))  # type: ignore[attr-defined]
    ref = ask(org, document_ids=[doc])
    answered = work(org, ref.id)
    assert answered is not None
    assert answered.status == "done"  # the provider still answered, from the inputs alone
    assert "About the documents" in answered.note and str(doc) in answered.note
    (call,) = stub.calls
    assert call.documents == ()


def test_more_documents_than_one_request_takes_are_refused(
    world: World, refcap: Any, stub: Stub
) -> None:
    org = buyer(world, "refmod.basic")
    with pytest.raises(service.InvalidRequest, match="at most"):
        ask(org, document_ids=[uuid.uuid4() for _ in range(service.MAX_DOCUMENTS + 1)])


# -- what a model said is append-only ---------------------------------------------------


def test_the_application_role_cannot_rewrite_what_a_model_said(
    world: World, refcap: Any, stub: Stub
) -> None:
    org = buyer(world, "refmod.basic")
    ref = ask(org)
    work(org, ref.id)
    with tenant_session(org_id=org.id, org_kind=org.kind) as db:
        with pytest.raises(DBAPIError):
            db.execute(
                text("UPDATE ai_results SET output = '{}'::jsonb WHERE request_id = :id"),
                {"id": ref.id},
            )
    with tenant_session(org_id=org.id, org_kind=org.kind) as db:
        with pytest.raises(DBAPIError):
            db.execute(text("DELETE FROM ai_results WHERE request_id = :id"), {"id": ref.id})


def test_the_application_role_cannot_rewrite_what_was_asked(
    world: World, refcap: Any, stub: Stub
) -> None:
    """Only a request's outcome columns are grantable. The capability, the provider, who
    asked and which documents went in are the provenance; they are immutable by the role
    that serves requests."""
    org = buyer(world, "refmod.basic")
    ref = ask(org)
    for column, value in (("capability", "'other'"), ("requested_by", "gen_random_uuid()")):
        with tenant_session(org_id=org.id, org_kind=org.kind) as db:
            with pytest.raises(DBAPIError, match="permission denied"):
                db.execute(
                    text(f"UPDATE ai_requests SET {column} = {value} WHERE id = :id"),  # noqa: S608
                    {"id": ref.id},
                )


# -- metering ---------------------------------------------------------------------------


def test_usage_counts_what_was_asked_and_what_it_cost(
    world: World, refcap: Any, stub: Stub
) -> None:
    org = buyer(world, "refmod.basic")
    stub.cost_micro = 1000
    done = ask(org)
    work(org, done.id)
    ask(org)  # left queued
    stub.output = {"bad": 1}
    failed = ask(org)
    work(org, failed.id)
    with tenant_session(org_id=org.id, org_kind=org.kind) as db:
        counted = gateway.usage(db, org.id)
    assert counted["requests"] == 3
    # The answer that did not fit was paid for too, so it counts towards the month's limit.
    assert counted["cost_micro"] == 2000
    assert {(r["status"], r["requests"]) for r in counted["by_capability"]} == {
        ("done", 1),
        ("queued", 1),
        ("failed", 1),
    }


# -- the adapters that actually exist ---------------------------------------------------


def test_with_no_provider_configured_every_capability_falls_back_to_manual_entry() -> None:
    """Decision D24 is open, so this is today's real behaviour and the production default."""
    out = ai.NoProvider().run(ai.AiCall("quotation.extract.v1", "v1", {}))
    assert out.output is None
    assert "by hand" in out.note


def test_the_simulated_provider_produces_nothing_unless_fixtures_are_switched_on() -> None:
    call = ai.AiCall("quotation.extract.v1", "v1", {"rfq_id": "r"})
    assert ai.SimulatedProvider().run(call).output is None
    allowed = replace(call, fixtures_allowed=True)
    assert ai.SimulatedProvider().run(allowed).output is not None


def test_every_fixture_fits_its_capability_and_says_it_is_an_example() -> None:
    """A fixture is validated exactly like any provider's output, so a fixture that drifts
    from its schema is rejected rather than shown in a demo."""
    vendor = str(uuid.uuid4())
    inputs: dict[str, Any] = {
        "rfq.match_vendors.v1": {"category": "cement", "vendor_org_ids": (vendor,)},
    }
    # Words about somebody's own figures have no example: an invented one would be a lie.
    without = {c for c in capabilities.REGISTRY if ".explain_" in c or c.startswith("assistant.")}
    without.add("company.summarise.v1")
    for cap in capabilities.REGISTRY.values():
        produced = fixture_for(
            ai.AiCall(cap.id, cap.prompt_version, inputs.get(cap.id, {}), fixtures_allowed=True)
        )
        if cap.id in without:
            assert produced.output is None, cap.id
            continue
        assert produced.output is not None, cap.id
        cap.output.model_validate(produced.output)
        assert "imulated" in produced.note or "No ranking" in str(produced.output)


def test_a_simulated_vendor_match_invents_no_order_over_real_companies() -> None:
    """The vendors are real organisations of the company looking at the screen. A demo
    ranking over them would be a statement about those companies, so they come back in the
    order the caller already had them, each saying plainly that nothing was matched."""
    ids = [str(uuid.uuid4()) for _ in range(3)]
    produced = fixture_for(
        ai.AiCall(
            "rfq.match_vendors.v1",
            "v1",
            {"category": "cement", "vendor_org_ids": tuple(ids)},
            fixtures_allowed=True,
        )
    )
    assert produced.output is not None
    assert [s["vendor_org_id"] for s in produced.output["suggestions"]] == ids
    assert all("No ranking" in s["reason"] for s in produced.output["suggestions"])


def test_an_unknown_provider_name_is_refused() -> None:
    with pytest.raises(ai.ProviderError):
        ai.build_provider("gpt-whatever")


def test_production_refuses_a_simulated_provider_and_demo_fixtures() -> None:
    def settings(**over: Any) -> Settings:
        return Settings(
            environment=Environment.PRODUCTION,
            database_url="postgresql+psycopg://u:p@h/d",
            database_owner_url="postgresql+psycopg://u:p@h/d",
            **over,
        )

    with pytest.raises(ConfigurationError, match="GOXL_AI_PROVIDER is 'simulated'"):
        validate_for_environment(settings(ai_provider="simulated"))
    with pytest.raises(ConfigurationError, match="GOXL_AI_FIXTURES"):
        validate_for_environment(settings(ai_provider="none", ai_fixtures=True))
    # Production is refused for other reasons too (secrets, storage); what matters is that
    # 'none' - the manual path - is not one of them.
    with pytest.raises(ConfigurationError) as refused:
        validate_for_environment(settings(ai_provider="none"))
    assert "GOXL_AI_PROVIDER" not in str(refused.value)
    assert "GOXL_AI_FIXTURES" not in str(refused.value)


# -- the endpoints ----------------------------------------------------------------------


def test_the_api_serves_the_catalogue_a_result_and_the_usage(
    world: World, refcap: Any, stub: Stub
) -> None:
    org = buyer(world, "refmod.basic")
    head = world.user(org)
    ref = ask(org)
    work(org, ref.id)

    listed = world.client.get("/api/v1/ai/capabilities", headers=head)
    assert listed.status_code == 200
    assert listed.json()["method"] == "ai"
    assert any(c["id"] == "quotation.extract.v1" for c in listed.json()["capabilities"])

    one = world.client.get(f"/api/v1/ai/requests/{ref.id}", headers=head)
    assert one.status_code == 200
    body = one.json()
    assert body["status"] == "done"
    assert body["output"] == {"value": "as written"}
    assert (body["provider"], body["simulated"], body["method"]) == ("stub", False, "ai")

    used = world.client.get("/api/v1/ai/usage", headers=head)
    assert used.status_code == 200 and used.json()["requests"] == 1


def test_there_is_no_endpoint_that_asks_for_an_ai_run(world: World) -> None:
    """A screen cannot spend the company's AI budget. The owning module submits inside its
    own route, after its own permission check - the gateway knows the licence, not the role."""
    paths = {
        route.path
        for route in world.client.app.routes  # type: ignore[union-attr]
        if getattr(route, "path", "").startswith("/api/v1/ai/")
    }
    assert all(
        "POST" not in getattr(route, "methods", set())
        for route in world.client.app.routes  # type: ignore[union-attr]
        if getattr(route, "path", "").startswith("/api/v1/ai/")
    )
    assert paths <= {
        "/api/v1/ai/capabilities",
        "/api/v1/ai/requests/{request_id}",
        "/api/v1/ai/usage",
    }


def test_a_vendor_has_no_ai_capabilities(world: World) -> None:
    from app.core.principal import OrgKind

    vendor = world.org(OrgKind.VENDOR)
    head = world.user(vendor)
    for path in ("/api/v1/ai/capabilities", "/api/v1/ai/usage"):
        assert world.client.get(path, headers=head).status_code == 403


def test_another_company_cannot_read_a_request_over_the_api(
    world: World, refcap: Any, stub: Stub
) -> None:
    org = buyer(world, "refmod.basic")
    ref = ask(org)
    outsider = world.user(buyer(world, "refmod.basic"))
    assert world.client.get(f"/api/v1/ai/requests/{ref.id}", headers=outsider).status_code == 404


def test_a_provider_swapped_after_the_ask_is_refused_not_mislabelled(
    world: World, refcap: Any
) -> None:
    """A request's provenance is immutable, so an answer cannot be stored under labels that
    describe a different provider. Storing a real provider's answer marked "simulated" - or
    the reverse - is precisely the mislabelling hard rule 4 exists to prevent."""
    org = buyer(world, "refmod.basic")
    first = Stub(name="stub", output={"value": "ok"})
    ai.set_provider(first)
    try:
        ref = ask(org)
        swapped = Stub(name="other", model="other-1", output={"value": "ok"})
        ai.set_provider(swapped)
        answered = work(org, ref.id)
    finally:
        ai.set_provider(None)
    assert answered is not None
    assert answered.status == "failed"
    assert answered.output is None
    assert "provider changed" in answered.note and "Ask again" in answered.note
    assert (answered.provider, answered.model) == ("stub", "stub-1")
    assert swapped.calls == []
