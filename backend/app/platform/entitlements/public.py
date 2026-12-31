"""Public interface: is a capability available to an organisation right now?

Used by every route (via `requires`), by public services called from other modules
(via `ensure_available`) and by the job runner. See ADR-0013.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import remembered
from app.core.errors import Forbidden, NotAvailable
from app.core.http import RequestContext, get_context, requires_platform
from app.core.registry_state import get_registry
from app.platform.entitlements.models import (
    OrganisationCapabilitySetting,
    OrganisationEntitlement,
)
from app.platform.organisations.public import OrgStatus, get_status, hidden_modules

# Capabilities named by route guards, validated against the registry at start-up
# (`validate_declared`), because routers are imported while the registry is being built.
_DECLARED: set[str] = set()


def validate_declared() -> None:
    registry = get_registry()
    for capability in sorted(_DECLARED):
        registry.module_of(capability)


def available_capabilities(db: Session, org_id: uuid.UUID) -> set[str]:
    """Effective capabilities: workspace active ∩ entitled ∩ not switched off (by the
    organisation or its business-model profile) ∩ dependencies met."""
    return set(remembered(db, ("capabilities", org_id), lambda: _available(db, org_id)))


def _available(db: Session, org_id: uuid.UUID) -> set[str]:
    if get_status(db, org_id) is not OrgStatus.ACTIVE:
        return set()
    entitled = set(
        db.scalars(
            select(OrganisationEntitlement.capability_id).where(
                OrganisationEntitlement.org_id == org_id
            )
        )
    )
    switched_off = set(
        db.scalars(
            select(OrganisationCapabilitySetting.capability_id).where(
                OrganisationCapabilitySetting.org_id == org_id,
                OrganisationCapabilitySetting.enabled.is_(False),
            )
        )
    )
    registry = get_registry()
    for module_id in hidden_modules(db, org_id):
        if module_id in registry.modules:
            switched_off.update(c.id for c in registry.caps_of(module_id))
    return registry.effective(entitled, switched_off)


def is_available(db: Session, org_id: uuid.UUID, capability: str) -> bool:
    get_registry().module_of(capability)  # unknown capability is a programming error
    return capability in available_capabilities(db, org_id)


def ensure_available(db: Session, org_id: uuid.UUID, capability: str) -> None:
    """For public services and jobs. Raises NotAvailable (404) if not available."""
    if not is_available(db, org_id, capability):
        raise NotAvailable()


def requires(capability: str, permission: str | None = None) -> Callable[..., RequestContext]:
    """Route dependency: capability available to the caller's organisation, then permission.

    Order matters: an unavailable capability is 404 even for users holding the permission,
    so the existence of unlicensed modules is not disclosed.
    """
    _DECLARED.add(capability)

    def dependency(ctx: Annotated[RequestContext, Depends(get_context)]) -> RequestContext:
        if ctx.principal.is_platform:
            raise NotAvailable()
        ensure_available(ctx.db, ctx.principal.org_id, capability)
        if permission is not None and permission not in ctx.principal.permissions:
            raise Forbidden()
        return ctx

    return dependency


__all__ = [
    "available_capabilities",
    "ensure_available",
    "is_available",
    "requires",
    "requires_platform",
    "validate_declared",
]
