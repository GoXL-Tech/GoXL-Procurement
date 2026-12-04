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
    OrganisationCapabilitySetting,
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


# -- the company's own on/off switch (Organisation Setup & Rules, screen 3) --------------------


def module_switches(db: Session, org_id: uuid.UUID) -> list[dict[str, object]]:
    """Every optional capability this company is licensed for, and whether it has switched
    it on. Licensing is the platform's business; switching is the company's."""
    registry = get_registry()
    entitled = current_entitlements(db, org_id)
    off = {
        row.capability_id
        for row in db.execute(
            select(OrganisationCapabilitySetting).where(
                OrganisationCapabilitySetting.org_id == org_id,
                OrganisationCapabilitySetting.enabled.is_(False),
            )
        ).scalars()
    }
    out: list[dict[str, object]] = []
    for capability_id in sorted(entitled):
        entry = registry.capabilities.get(capability_id)
        out.append(
            {
                "capability_id": capability_id,
                "module_id": registry.module_of(capability_id),
                "name": entry[0].name if entry else capability_id,
                "enabled": capability_id not in off,
            }
        )
    return out


def set_module_switch(
    db: Session, *, org_id: uuid.UUID, actor: uuid.UUID, capability_id: str, enabled: bool
) -> list[dict[str, object]]:
    """Switch one of the company's licensed modules on or off.

    Switching off is refused while something it is licensed for still depends on it, so a
    company cannot leave itself with a module whose foundation is gone. The check is the
    same one the platform uses when revoking a licence.
    """
    registry = get_registry()
    entitled = current_entitlements(db, org_id)
    if capability_id not in entitled:
        raise NotAvailable()
    if not enabled:
        off = {
            row.capability_id
            for row in db.execute(
                select(OrganisationCapabilitySetting).where(
                    OrganisationCapabilitySetting.org_id == org_id,
                    OrganisationCapabilitySetting.enabled.is_(False),
                )
            ).scalars()
        }
        try:
            registry.check_removal(entitled - off, {capability_id})
        except DependencyError as exc:
            raise Conflict(str(exc)) from exc
    db.merge(
        OrganisationCapabilitySetting(
            org_id=org_id, capability_id=capability_id, enabled=enabled, updated_by=actor
        )
    )
    record(
        db,
        org_id=org_id,
        action="entitlements.module_switched",
        actor_user_id=actor,
        subject_type="capability",
        subject_id=capability_id,
        data={"enabled": enabled},
    )
    return module_switches(db, org_id)
