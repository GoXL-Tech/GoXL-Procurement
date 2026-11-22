"""Entitlement changes (platform context only). Always stores a dependency-closed set."""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.modules import DependencyError, RegistryError
from app.core.registry_state import get_registry
from app.platform.audit.public import record
from app.platform.entitlements.models import (
    OrganisationEntitlement,
    Package,
    PackageCapability,
)
from app.platform.organisations.public import get_kind


def current_entitlements(db: Session, org_id: uuid.UUID) -> set[str]:
    return set(
        db.scalars(
            select(OrganisationEntitlement.capability_id).where(
                OrganisationEntitlement.org_id == org_id
            )
        )
    )


def _require_buyer(db: Session, org_id: uuid.UUID) -> None:
    kind = get_kind(db, org_id)
    if kind is None:
        raise NotAvailable()
    if kind != "buyer":
        raise Conflict("only buyer organisations hold entitlements")


def grant(
    db: Session,
    *,
    org_id: uuid.UUID,
    capabilities: Iterable[str],
    source: str,
    actor_user_id: uuid.UUID,
    actor_org_id: uuid.UUID,
) -> set[str]:
    """Add capabilities plus everything they depend on. Returns the capabilities added."""
    _require_buyer(db, org_id)
    registry = get_registry()
    current = current_entitlements(db, org_id)
    try:
        target = registry.closure(current | set(capabilities))
    except RegistryError as exc:
        raise Conflict(str(exc)) from exc
    added = target - current
    for cid in sorted(added):
        db.add(
            OrganisationEntitlement(
                org_id=org_id, capability_id=cid, source=source, granted_by=actor_user_id
            )
        )
    if added:
        db.flush()
        record(
            db,
            org_id=org_id,
            action="entitlements.granted",
            actor_user_id=actor_user_id,
            actor_org_id=actor_org_id,
            data={"added": sorted(added), "source": source},
        )
    return added


def revoke(
    db: Session,
    *,
    org_id: uuid.UUID,
    capabilities: Iterable[str],
    actor_user_id: uuid.UUID,
    actor_org_id: uuid.UUID,
) -> set[str]:
    """Remove capabilities; refused if any remaining capability depends on them."""
    _require_buyer(db, org_id)
    current = current_entitlements(db, org_id)
    remove = set(capabilities) & current
    try:
        get_registry().check_removal(current, remove)
    except DependencyError as exc:
        raise Conflict(str(exc)) from exc
    if remove:
        db.execute(
            delete(OrganisationEntitlement).where(
                OrganisationEntitlement.org_id == org_id,
                OrganisationEntitlement.capability_id.in_(remove),
            )
        )
        record(
            db,
            org_id=org_id,
            action="entitlements.revoked",
            actor_user_id=actor_user_id,
            actor_org_id=actor_org_id,
            data={"removed": sorted(remove)},
        )
    return remove


def create_package(db: Session, *, code: str, name: str, capabilities: Iterable[str]) -> Package:
    caps = set(capabilities)
    try:
        closed = get_registry().closure(caps)
    except RegistryError as exc:
        raise Conflict(str(exc)) from exc
    if closed != caps:
        raise Conflict(f"package is not dependency-closed; add {sorted(closed - caps)}")
    package = Package(id=uuid.uuid4(), code=code, name=name)
    db.add(package)
    db.flush()
    db.add_all(PackageCapability(package_id=package.id, capability_id=c) for c in sorted(caps))
    db.flush()
    return package


def assign_package(
    db: Session,
    *,
    org_id: uuid.UUID,
    package_code: str,
    actor_user_id: uuid.UUID,
    actor_org_id: uuid.UUID,
) -> set[str]:
    package = db.scalar(select(Package).where(Package.code == package_code))
    if package is None:
        raise NotAvailable()
    caps = set(
        db.scalars(
            select(PackageCapability.capability_id).where(
                PackageCapability.package_id == package.id
            )
        )
    )
    return grant(
        db,
        org_id=org_id,
        capabilities=caps,
        source=f"package:{package.code}",
        actor_user_id=actor_user_id,
        actor_org_id=actor_org_id,
    )
