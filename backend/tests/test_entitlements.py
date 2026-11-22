"""Founder condition 5: dependency closure and backend enforcement of module availability."""

from __future__ import annotations

from sqlalchemy import text

from app.core.db import owner_engine
from app.core.principal import OrgKind
from tests.conftest import World

ITEMS = "/api/v1/refmod/items"
SUMMARY = "/api/v1/refdep/summary"


def platform_admin(world: World) -> dict[str, str]:
    return world.user(world.org(OrgKind.PLATFORM), "entitlements.manage")


def test_new_workspace_pending_activation_has_nothing(world: World) -> None:
    org = world.org(status="pending_activation")
    world.entitle(org, "refmod.basic")  # even if entitled, inactive workspaces get nothing
    h = world.user(org, "refmod.write")
    assert world.client.get(ITEMS, headers=h).status_code == 404
    assert world.client.get("/api/v1/me/capabilities", headers=h).json()["capabilities"] == []


def test_active_workspace_without_package_has_nothing(world: World) -> None:
    h = world.user(world.org(), "refmod.write")
    assert world.client.get(ITEMS, headers=h).status_code == 404
    assert world.client.get(SUMMARY, headers=h).status_code == 404


def test_suspended_workspace_loses_access(world: World) -> None:
    org = world.org(status="suspended")
    world.entitle(org, "refmod.basic")
    assert world.client.get(ITEMS, headers=world.user(org)).status_code == 404


def test_unavailable_is_404_before_permission_check(world: World) -> None:
    h = world.user(world.org())  # no permission, no entitlement
    assert world.client.post(ITEMS, json={"name": "x"}, headers=h).status_code == 404


def test_missing_permission_is_403_when_available(world: World) -> None:
    org = world.org()
    world.entitle(org, "refmod.basic")
    h = world.user(org)  # no refmod.write
    assert world.client.get(ITEMS, headers=h).status_code == 200
    assert world.client.post(ITEMS, json={"name": "x"}, headers=h).status_code == 403


def test_capability_requirement_enforced(world: World) -> None:
    org = world.org()
    world.entitle(org, "refmod.basic")
    h = world.user(org)
    assert world.client.get("/api/v1/refmod/export", headers=h).status_code == 404
    world.entitle(org, "refmod.export")
    assert world.client.get("/api/v1/refmod/export", headers=h).status_code == 200


def test_grant_applies_dependency_closure_and_audits(world: World) -> None:
    org = world.org()
    admin = platform_admin(world)
    r = world.client.post(
        f"/api/v1/platform/organisations/{org.id}/entitlements/grant",
        json={"capabilities": ["refdep.basic"]},
        headers=admin,
    )
    assert r.status_code == 200, r.text
    assert set(r.json()["entitlements"]) == {"refdep.basic", "refmod.basic"}
    assert world.client.get(SUMMARY, headers=world.user(org)).status_code == 200
    with owner_engine().connect() as conn:
        actions = (
            conn.execute(text("SELECT action FROM audit_events WHERE org_id = :o"), {"o": org.id})
            .scalars()
            .all()
        )
    assert "entitlements.granted" in actions


def test_revoking_a_dependency_is_refused(world: World) -> None:
    org = world.org()
    admin = platform_admin(world)
    base = f"/api/v1/platform/organisations/{org.id}/entitlements"
    world.client.post(f"{base}/grant", json={"capabilities": ["refdep.basic"]}, headers=admin)
    r = world.client.post(f"{base}/revoke", json={"capabilities": ["refmod.basic"]}, headers=admin)
    assert r.status_code == 409
    assert "refdep.basic" in r.json()["detail"]
    r = world.client.post(f"{base}/revoke", json={"capabilities": ["refdep.basic"]}, headers=admin)
    assert r.status_code == 200
    assert r.json()["entitlements"] == ["refmod.basic"]


def test_switching_off_a_dependency_disables_dependants(world: World) -> None:
    org = world.org()
    world.entitle(org, "refmod.basic", "refdep.basic")
    h = world.user(org)
    assert world.client.get(SUMMARY, headers=h).status_code == 200
    world.switch_off(org, "refmod.basic")
    assert world.client.get(ITEMS, headers=h).status_code == 404
    assert world.client.get(SUMMARY, headers=h).status_code == 404


def test_stored_entitlement_without_dependency_is_not_honoured(world: World) -> None:
    """Defence in depth: a corrupted, non-closed entitlement set does not grant access."""
    org = world.org()
    world.entitle(org, "refdep.basic")  # bypasses the service, so no closure
    assert world.client.get(SUMMARY, headers=world.user(org)).status_code == 404


def test_cross_module_service_call_checks_availability(world: World) -> None:
    from app.core.db import tenant_session
    from app.core.errors import NotAvailable
    from tests.fixtures.refmod.public import count_items

    org = world.org()
    with tenant_session(org_id=org.id, org_kind=OrgKind.BUYER) as db:
        try:
            count_items(db, org.id)
            raised = False
        except NotAvailable:
            raised = True
    assert raised


def test_platform_routes_reject_tenants_and_tenant_routes_reject_platform(world: World) -> None:
    org = world.org()
    world.entitle(org, "refmod.basic")
    tenant = world.user(org, "entitlements.manage")
    url = f"/api/v1/platform/organisations/{org.id}/entitlements"
    assert world.client.get(url, headers=tenant).status_code == 404
    admin = platform_admin(world)
    assert world.client.get(ITEMS, headers=admin).status_code == 404
    no_perm = world.user(world.org(OrgKind.PLATFORM))
    assert world.client.get(url, headers=no_perm).status_code == 403


def test_vendor_organisation_cannot_hold_entitlements(world: World) -> None:
    vendor = world.org(OrgKind.VENDOR)
    r = world.client.post(
        f"/api/v1/platform/organisations/{vendor.id}/entitlements/grant",
        json={"capabilities": ["refmod.basic"]},
        headers=platform_admin(world),
    )
    assert r.status_code == 409


def test_packages_must_be_closed_and_assign_with_closure(world: World) -> None:
    admin = platform_admin(world)
    r = world.client.post(
        "/api/v1/platform/packages",
        json={"code": "open-pkg", "name": "x", "capabilities": ["refdep.basic"]},
        headers=admin,
    )
    assert r.status_code == 409
    r = world.client.post(
        "/api/v1/platform/packages",
        json={"code": "pkg-a", "name": "A", "capabilities": ["refdep.basic", "refmod.basic"]},
        headers=admin,
    )
    assert r.status_code == 201, r.text
    org = world.org()
    r = world.client.post(f"/api/v1/platform/organisations/{org.id}/packages/pkg-a", headers=admin)
    assert r.status_code == 200
    caps = world.client.get("/api/v1/me/capabilities", headers=world.user(org)).json()
    assert caps["capabilities"] == ["refdep.basic", "refmod.basic"]


def test_tenant_cannot_write_its_own_entitlements(world: World) -> None:
    import pytest
    from sqlalchemy.exc import ProgrammingError

    from app.core.db import tenant_session

    org = world.org()
    with pytest.raises(ProgrammingError, match="row-level security"):
        with tenant_session(org_id=org.id, org_kind=OrgKind.BUYER) as db:
            db.execute(
                text(
                    "INSERT INTO organisation_entitlements (org_id, capability_id, source)"
                    " VALUES (:o, 'refmod.basic', 'self')"
                ),
                {"o": org.id},
            )
