"""The gateway: ask a named capability, get a validated, labelled, provenanced answer.

Three steps, deliberately separate.

1. `submit` — the asking module's capability is checked, its inputs are validated, and a
   provenance row is written with status `queued`. It returns at once, because a provider
   call is a network call and no screen should wait on one inside a business transaction.
2. `run` — the worker step. It re-checks the entitlement, reads the documents **through
   the owning module** (`documents.public.read_bytes`, which only the owner may call),
   parses them deterministically, hands the text to the provider as data, validates what
   comes back against the capability's output model, and records the outcome either way.
3. `result` — what the model said, with its provenance and labels, or `None` while the
   request is still queued.

What drives step 2 in a deployment is still open, exactly as it is for the event relay's
`drain()`: a scheduled worker is a deployment decision nobody has taken. `run` is
idempotent, so a worker that retries a request already answered changes nothing.

Four rules of `ai-architecture.md` live in this file rather than in a comment elsewhere:

* **A failure is a recorded outcome, never an exception the caller has to handle and never
  a silent default.** No provider, a refusal, a crash, output that does not fit the schema
  — each ends as a `failed` request with a note the screen can show, and the consuming
  module falls back to manual entry.
* **Every result is labelled.** `method` is always `"ai"` here, and `simulated` comes from
  the adapter, not from configuration read later.
* **A document is data.** Its text goes into `AiCall.documents`, never into an
  instruction, and the answer is schema-validated, so text inside a tender cannot reach a
  field that the capability does not declare.
* **Nothing here decides anything.** The gateway writes no business record, and no
  consuming module may apply an output without a person accepting it.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import NotAvailable
from app.core.registry_state import get_registry
from app.integrations import ai
from app.integrations.parsing import InvalidDocument, InvalidSheet, read_any
from app.platform.ai_gateway import capabilities
from app.platform.audit.public import record
from app.platform.documents.public import get as document_meta
from app.platform.documents.public import read_bytes
from app.platform.entitlements.public import ensure_available

MODULE = "ai_gateway"
METHOD = "ai"
MAX_DOCUMENTS = 10
QUEUED = "queued"
DONE = "done"
FAILED = "failed"

NO_PROVIDER_NOTE = "No AI result is available. Enter the values by hand."


class InvalidRequest(ValueError):
    """The asking module's inputs do not fit the capability it named."""


@dataclass(frozen=True)
class AiRequestRef:
    """What `submit` gives back: enough to ask again later, and the labels a screen needs
    before any answer exists ("AI, simulated" vs "AI, <provider>")."""

    id: uuid.UUID
    capability: str
    status: str
    provider: str
    model: str
    prompt_version: str
    simulated: bool
    method: str = METHOD


@dataclass(frozen=True)
class AiResult:
    """What the model said, with everything needed to judge it.

    `output` is `None` for a request that produced nothing — queued, refused or failed —
    and `note` says why. A consumer must handle that case; it is the normal case while no
    provider is configured.
    """

    request_id: uuid.UUID
    capability: str
    status: str
    output: dict[str, Any] | None
    confidences: dict[str, Any]
    sources: dict[str, Any]
    provider: str
    model: str
    prompt_version: str
    simulated: bool
    note: str
    latency_ms: int | None
    cost_micro: int
    method: str = METHOD


def catalogue() -> list[dict[str, Any]]:
    """Every capability this gateway offers, with the output schema a consumer can expect
    and the labels of the provider that would answer today."""
    p = ai.provider()
    return [
        {
            "id": cap.id,
            "requires": cap.requires,
            "prompt_version": cap.prompt_version,
            "description": cap.description,
            "output_schema": cap.output_schema(),
            "provider": p.name,
            "model": p.model,
            "simulated": p.simulated,
            "method": METHOD,
        }
        for cap in capabilities.REGISTRY.values()
    ]


def submit(
    db: Session,
    *,
    capability: str,
    org_id: uuid.UUID,
    requested_by: uuid.UUID,
    inputs: dict[str, Any] | None = None,
    document_ids: list[uuid.UUID] | None = None,
) -> AiRequestRef:
    """Record an ask. Raises `NotAvailable` if the asking module is not licensed here, and
    `InvalidRequest` if its inputs do not fit the capability."""
    cap = capabilities.get(capability)
    ensure_available(db, org_id, cap.requires)
    documents = list(document_ids or ())
    if len(documents) > MAX_DOCUMENTS:
        raise InvalidRequest(f"at most {MAX_DOCUMENTS} documents in one request")
    try:
        validated = cap.inputs.model_validate(inputs or {})
    except ValidationError as exc:
        raise InvalidRequest(
            f"inputs do not fit {capability}: {exc.error_count()} problem(s)"
        ) from exc

    p = ai.provider()
    request_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO ai_requests (id, org_id, capability, requires, provider, model,"
            " prompt_version, simulated, document_ids, inputs, requested_by)"
            " VALUES (:id, :org, :cap, :req, :provider, :model, :pv, :sim,"
            " CAST(:docs AS uuid[]), CAST(:inputs AS jsonb), :by)"
        ),
        {
            "id": request_id,
            "org": org_id,
            "cap": cap.id,
            "req": cap.requires,
            "provider": p.name,
            "model": p.model,
            "pv": cap.prompt_version,
            "sim": p.simulated,
            "docs": documents,
            "inputs": validated.model_dump_json(),
            "by": requested_by,
        },
    )
    record(
        db,
        org_id=org_id,
        action="ai.requested",
        subject_type="ai_request",
        subject_id=str(request_id),
        actor_user_id=requested_by,
        data={"capability": cap.id, "provider": p.name, "simulated": p.simulated},
    )
    return AiRequestRef(
        request_id, cap.id, QUEUED, p.name, p.model, cap.prompt_version, p.simulated
    )


def _row(db: Session, request_id: uuid.UUID) -> Any:
    return db.execute(
        text(
            "SELECT id, org_id, capability, requires, provider, model, prompt_version,"
            " simulated, document_ids, inputs, status, note, latency_ms, cost_micro"
            " FROM ai_requests WHERE id = :id"
        ),
        {"id": request_id},
    ).one_or_none()


def _documents(
    db: Session, row: Any, owner_module: str
) -> tuple[tuple[ai.DocumentText, ...], list[str]]:
    """Each document's text, parsed deterministically and read through its owning module.

    A document that cannot be read is left out rather than failing the whole request: a
    tender pack of five files should still be read when one of them is a scan. But it is
    **said**, in the returned notes, and those notes end up on the request - an extraction
    made from three of five documents must not look like one made from all five.
    """
    out: list[ai.DocumentText] = []
    skipped: list[str] = []
    for document_id in row.document_ids or ():
        try:
            meta = document_meta(db, document_id, owner_module=owner_module)
            data = read_bytes(db, document_id, owner_module=owner_module)
            parsed = read_any(data, meta.safe_filename)
        except NotAvailable:
            skipped.append(f"{document_id}: not a file of the module that asked.")
            continue
        except (InvalidDocument, InvalidSheet) as exc:
            skipped.append(f"{document_id}: {exc}")
            continue
        except Exception as exc:  # a file missing from storage is an outcome, not a crash
            skipped.append(f"{document_id}: could not be read ({exc}).")
            continue
        if not parsed.has_text:
            skipped.append(f"{meta.safe_filename}: {parsed.note or 'nothing to read.'}")
            continue
        if parsed.note:
            skipped.append(f"{meta.safe_filename}: {parsed.note}")
        out.append(
            ai.DocumentText(
                str(document_id),
                meta.safe_filename,
                tuple((f.kind, f.number, f.text) for f in parsed.fragments),
            )
        )
    return tuple(out), skipped


def _spent_this_month(db: Session, org_id: uuid.UUID) -> int:
    return int(
        db.execute(
            text(
                "SELECT coalesce(sum(cost_micro), 0) FROM ai_requests"
                " WHERE org_id = :o AND created_at >= date_trunc('month', now())"
            ),
            {"o": org_id},
        ).scalar_one()
    )


def _finish(
    db: Session,
    request_id: uuid.UUID,
    status: str,
    note: str,
    started: float,
    cost_micro: int = 0,  # an answer nobody could use is still paid for
) -> None:
    db.execute(
        text(
            "UPDATE ai_requests SET status = :s, note = :n, answered_at = now(),"
            " latency_ms = :ms, cost_micro = :cost WHERE id = :id"
        ),
        {
            "cost": max(0, cost_micro),
            "s": status,
            "n": note[:2000],
            "ms": int((time.monotonic() - started) * 1000),
            "id": request_id,
        },
    )


def _validate_output(cap: capabilities.Capability, raw: dict[str, Any]) -> BaseModel:
    return cap.output.model_validate(raw)


def run(db: Session, request_id: uuid.UUID) -> AiResult | None:
    """Call the provider for one queued request and record the outcome.

    Returns the result, or None if there is no such request in this tenant. A request that
    is not queued any more is returned as it stands, so a retrying worker is harmless.
    """
    row = _row(db, request_id)
    if row is None:
        return None
    if row.status != QUEUED:
        return result(db, request_id)
    cap = capabilities.get(row.capability)
    started = time.monotonic()

    # The licence can lapse between the ask and the call; it is re-checked, as jobs do.
    try:
        ensure_available(db, row.org_id, row.requires)
    except NotAvailable:
        _finish(db, request_id, FAILED, "The module that asked is no longer licensed.", started)
        return result(db, request_id)

    # The provider was recorded when the ask was made, and a request's provenance is
    # immutable. If the installation has been switched to a different provider since, this
    # request cannot be answered under the labels it carries - storing an answer from one
    # provider under another's name, or an unsimulated answer marked "simulated", is exactly
    # the mislabelling hard rule 4 exists to prevent. So it fails and says to ask again.
    configured = ai.provider()
    if (configured.name, configured.model, configured.simulated) != (
        row.provider,
        row.model,
        row.simulated,
    ):
        _finish(
            db,
            request_id,
            FAILED,
            f"The AI provider changed from {row.provider}/{row.model} to"
            f" {configured.name}/{configured.model} after this was asked. Ask again.",
            started,
        )
        return result(db, request_id)

    limit = get_settings().ai_monthly_limit_rupees
    if limit and not row.simulated and _spent_this_month(db, row.org_id) >= limit * 1_000_000:
        _finish(
            db, request_id, FAILED, "This month's AI limit for the company is used up.", started
        )
        return result(db, request_id)

    owner_module = get_registry().module_of(row.requires)
    documents, skipped = _documents(db, row, owner_module)
    # Whatever could not be read is said on the request, whichever way the call then goes.
    aside = (" About the documents - " + " ".join(skipped)) if skipped else ""
    call = ai.AiCall(
        capability=cap.id,
        prompt_version=cap.prompt_version,
        inputs=dict(row.inputs or {}),
        documents=documents,
        fixtures_allowed=bool(get_settings().ai_fixtures),
        output_schema=cap.output_schema(),
    )
    try:
        produced = configured.run(call)
    except Exception as exc:  # a provider failure is an outcome, not a crash
        _finish(db, request_id, FAILED, f"The AI provider failed: {exc}.{aside}", started)
        return result(db, request_id)

    if produced.output is None:
        _finish(
            db,
            request_id,
            FAILED,
            (produced.note or NO_PROVIDER_NOTE) + aside,
            started,
            produced.cost_micro,
        )
        return result(db, request_id)
    try:
        validated = _validate_output(cap, produced.output)
    except ValidationError as exc:
        # Schema validation is the line between a provider and this system's records.
        _finish(
            db,
            request_id,
            FAILED,
            f"The provider's answer did not fit {cap.id}: {exc.error_count()} problem(s)."
            f" {NO_PROVIDER_NOTE}{aside}",
            started,
            produced.cost_micro,
        )
        return result(db, request_id)

    db.execute(
        text(
            "INSERT INTO ai_results (request_id, org_id, output, confidences, sources)"
            " VALUES (:id, :org, CAST(:output AS jsonb), CAST(:conf AS jsonb),"
            " CAST(:src AS jsonb)) ON CONFLICT (request_id) DO NOTHING"
        ),
        {
            "id": request_id,
            "org": row.org_id,
            "output": validated.model_dump_json(),
            "conf": json.dumps(produced.confidences),
            "src": json.dumps(
                {
                    field: {"document_id": s.document_id, "kind": s.kind, "number": s.number}
                    for field, s in produced.sources.items()
                }
            ),
        },
    )
    db.execute(
        text(
            "UPDATE ai_requests SET status = :s, note = :n, answered_at = now(),"
            " latency_ms = :ms, cost_micro = :cost WHERE id = :id"
        ),
        {
            "s": DONE,
            "n": (produced.note + aside)[:2000],
            "ms": int((time.monotonic() - started) * 1000),
            "cost": max(0, produced.cost_micro),
            "id": request_id,
        },
    )
    record(
        db,
        org_id=row.org_id,
        action="ai.answered",
        subject_type="ai_request",
        subject_id=str(request_id),
        data={
            "capability": cap.id,
            "provider": row.provider,
            "simulated": row.simulated,
            "cost_micro": max(0, produced.cost_micro),
        },
    )
    return result(db, request_id)


def result(db: Session, request_id: uuid.UUID) -> AiResult | None:
    """The answer and its provenance, or None if this tenant has no such request."""
    row = _row(db, request_id)
    if row is None:
        return None
    stored = db.execute(
        text("SELECT output, confidences, sources FROM ai_results WHERE request_id = :id"),
        {"id": request_id},
    ).one_or_none()
    return AiResult(
        request_id=row.id,
        capability=row.capability,
        status=row.status,
        output=dict(stored.output) if stored else None,
        confidences=dict(stored.confidences) if stored else {},
        sources=dict(stored.sources) if stored else {},
        provider=row.provider,
        model=row.model,
        prompt_version=row.prompt_version,
        simulated=row.simulated,
        note=row.note,
        latency_ms=row.latency_ms,
        cost_micro=row.cost_micro,
    )


def usage(db: Session, org_id: uuid.UUID) -> dict[str, Any]:
    """What this company has asked for and what it cost: the metering R-301 requires."""
    rows = db.execute(
        text(
            "SELECT capability, status, count(*) AS n, coalesce(sum(cost_micro), 0) AS cost"
            " FROM ai_requests WHERE org_id = :o GROUP BY capability, status"
            " ORDER BY capability, status"
        ),
        {"o": org_id},
    ).all()
    return {
        "by_capability": [
            {"capability": r.capability, "status": r.status, "requests": r.n, "cost_micro": r.cost}
            for r in rows
        ],
        "requests": sum(r.n for r in rows),
        "cost_micro": sum(r.cost for r in rows),
    }
