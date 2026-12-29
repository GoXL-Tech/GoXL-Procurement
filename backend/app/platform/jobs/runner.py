"""Background jobs: every job runs inside one organisation's tenant context and only if
the capability it belongs to is available to that organisation at the moment it runs.

The capability is taken from the handler's registration, never from the job payload, so a
tampered envelope cannot run a job under a different capability. A queue backend (e.g.
Celery) only transports envelopes; it calls `run_job`. See ADR-0013.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.db import tenant_session
from app.core.principal import OrgKind
from app.core.registry_state import get_registry
from app.platform.audit.public import record
from app.platform.entitlements.public import is_available
from app.platform.organisations.public import get_kind

JobHandler = Callable[[Session, uuid.UUID, dict[str, Any]], None]


@dataclass(frozen=True)
class _Registration:
    capability: str
    handler: JobHandler


_HANDLERS: dict[str, _Registration] = {}


class JobEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    job_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    name: str
    org_id: uuid.UUID
    payload: dict[str, Any] = Field(default_factory=dict)


class JobOutcome(StrEnum):
    DONE = "done"
    REFUSED = "refused"  # capability unavailable or organisation unknown: never retried


def job(name: str, *, capability: str) -> Callable[[JobHandler], JobHandler]:
    def register(fn: JobHandler) -> JobHandler:
        if name in _HANDLERS:
            raise ValueError(f"job {name!r} already registered")
        _HANDLERS[name] = _Registration(capability, fn)
        return fn

    return register


def unregister(name: str) -> None:
    _HANDLERS.pop(name, None)


def registered(name: str) -> bool:
    return name in _HANDLERS


def run_job(envelope: JobEnvelope) -> JobOutcome:
    reg = _HANDLERS.get(envelope.name)
    if reg is None:
        raise LookupError(f"no handler for job {envelope.name!r}")
    get_registry().module_of(reg.capability)
    with tenant_session(org_id=envelope.org_id, org_kind=None) as db:
        kind = get_kind(db, envelope.org_id)
        if kind is None or not is_available(db, envelope.org_id, reg.capability):
            if kind is not None:
                record(
                    db,
                    org_id=envelope.org_id,
                    action="job.refused",
                    subject_type="job",
                    subject_id=str(envelope.job_id),
                    data={"name": envelope.name, "capability": reg.capability},
                )
            return JobOutcome.REFUSED
    # Run the handler in a fresh transaction with the organisation's full context.
    with tenant_session(org_id=envelope.org_id, org_kind=OrgKind(kind)) as db:
        if not is_available(db, envelope.org_id, reg.capability):
            return JobOutcome.REFUSED
        reg.handler(db, envelope.org_id, envelope.payload)
    return JobOutcome.DONE
