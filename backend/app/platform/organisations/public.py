"""Public interface of the organisations module."""

from __future__ import annotations

import uuid
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.platform.organisations.models import Organisation


class OrgStatus(StrEnum):
    PENDING_ACTIVATION = "pending_activation"
    ACTIVE = "active"
    SUSPENDED = "suspended"


def get_status(db: Session, org_id: uuid.UUID) -> OrgStatus | None:
    """Status of an organisation visible in the current tenant context, else None."""
    status = db.scalar(select(Organisation.status).where(Organisation.id == org_id))
    return OrgStatus(status) if status else None


def get_kind(db: Session, org_id: uuid.UUID) -> str | None:
    return db.scalar(select(Organisation.kind).where(Organisation.id == org_id))
