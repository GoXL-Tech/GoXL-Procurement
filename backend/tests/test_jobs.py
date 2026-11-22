"""Background jobs respect tenant boundaries and entitlements (ADR-0013)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import owner_engine
from app.platform.jobs.public import JobEnvelope, JobOutcome, job, run_job, unregister
from tests.conftest import World

SEEN: list[tuple[uuid.UUID, int]] = []


@pytest.fixture
def counting_job(world: World) -> Iterator[str]:
    name = f"refmod.count.{uuid.uuid4().hex[:6]}"

    @job(name, capability="refmod.basic")
    def handler(db: Session, org_id: uuid.UUID, payload: dict[str, Any]) -> None:
        n = db.execute(text("SELECT count(*) FROM ref_items")).scalar_one()
        SEEN.append((org_id, int(n)))

    yield name
    unregister(name)


def test_job_runs_in_its_own_tenant_context(world: World, counting_job: str) -> None:
    a, b = world.org(), world.org()
    world.entitle(a, "refmod.basic")
    world.entitle(b, "refmod.basic")
    ha = world.user(a, "refmod.write")
    for name in ("one", "two"):
        world.client.post("/api/v1/refmod/items", json={"name": name}, headers=ha)
    assert run_job(JobEnvelope(name=counting_job, org_id=a.id)) is JobOutcome.DONE
    assert run_job(JobEnvelope(name=counting_job, org_id=b.id)) is JobOutcome.DONE
    assert (a.id, 2) in SEEN and (b.id, 0) in SEEN


def test_job_refused_and_audited_when_capability_unavailable(
    world: World, counting_job: str
) -> None:
    org = world.org()  # active, no entitlement
    envelope = JobEnvelope(name=counting_job, org_id=org.id)
    assert run_job(envelope) is JobOutcome.REFUSED
    with owner_engine().connect() as conn:
        row = conn.execute(
            text("SELECT action, subject_id FROM audit_events WHERE org_id = :o"), {"o": org.id}
        ).one()
    assert row.action == "job.refused" and row.subject_id == str(envelope.job_id)


def test_job_refused_for_inactive_workspace(world: World, counting_job: str) -> None:
    org = world.org(status="pending_activation")
    world.entitle(org, "refmod.basic")
    assert run_job(JobEnvelope(name=counting_job, org_id=org.id)) is JobOutcome.REFUSED


def test_job_refused_for_unknown_organisation(world: World, counting_job: str) -> None:
    assert run_job(JobEnvelope(name=counting_job, org_id=uuid.uuid4())) is JobOutcome.REFUSED


def test_envelope_cannot_carry_a_capability(world: World, counting_job: str) -> None:
    with pytest.raises(ValidationError):
        JobEnvelope.model_validate(
            {"name": counting_job, "org_id": str(uuid.uuid4()), "capability": "other.x"}
        )
