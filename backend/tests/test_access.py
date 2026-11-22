"""Access control and initial Super Admin bootstrap (Phase 1, PR 5).

Uses real sessions and the real permission resolver (no test token authenticator).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind
from app.integrations.messaging import Messaging, SimulatedMessenger
from app.main import create_app
from app.platform.identity.public import VerifiedContact, create_user
from tests.conftest import EXTRA, Org, World

PW = "an adequately long password"
BOOTSTRAP = ("organisations.manage", "access.assign_initial_admin")


@dataclass
class Buyer:
    org_id: uuid.UUID
    admin_id: uuid.UUID
    admin: dict[str, str]


class Acx:
    def __init__(self, client: TestClient, world: World) -> None:
        self.client, self.world = client, world

    def user(
        self, org_id: uuid.UUID, *, verified: bool = True, kind: OrgKind = OrgKind.BUYER
    ) -> tuple[uuid.UUID, str]:
        email = f"u{uuid.uuid4().hex[:12]}@example.com"
        with tenant_session(org_id=org_id, org_kind=kind) as db:
            uid = create_user(
                db,
                org_id=org_id,
                full_name="User",
                password=PW,
                email=None if verified else email,
                verified=VerifiedContact("email", email) if verified else None,
            )
        return uid, email

    def login(self, email: str) -> dict[str, str]:
        r = self.client.post("/api/v1/auth/login", json={"identifier": email, "password": PW})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['token']}"}

    def grant_role(self, org_id: uuid.UUID, user_id: uuid.UUID, role: str) -> None:
        with owner_engine().begin() as conn:
            conn.execute(
                text("INSERT INTO user_roles (org_id, user_id, role_code) VALUES (:o, :u, :r)"),
                {"o": org_id, "u": user_id, "r": role},
            )

    def platform_admin(self) -> dict[str, str]:
        org = self.world.org(OrgKind.PLATFORM)
        uid, email = self.user(org.id, kind=OrgKind.PLATFORM)
        self.grant_role(org.id, uid, "platform_administrator")
        return self.login(email)

    def pending_buyer(self) -> tuple[uuid.UUID, uuid.UUID, str]:
        org = self.world.org(status="pending_activation")
        uid, email = self.user(org.id)
        return org.id, uid, email

    def activate(
        self, org_id: uuid.UUID, user_id: uuid.UUID, platform: dict[str, str] | None = None
    ) -> int:
        r = self.client.post(
            f"/api/v1/platform/organisations/{org_id}/activate",
            json={"initial_super_admin_user_id": str(user_id)},
            headers=platform or self.platform_admin(),
        )
        return r.status_code

    def buyer(self) -> Buyer:
        org_id, uid, email = self.pending_buyer()
        assert self.activate(org_id, uid) == 200
        return Buyer(org_id, uid, self.login(email))

    def member(self, b: Buyer, *roles: str) -> tuple[uuid.UUID, dict[str, str]]:
        uid, email = self.user(b.org_id)
        for role in roles:
            self.grant_role(b.org_id, uid, role)
        return uid, self.login(email)

    def perms(self, b: Buyer, user_id: uuid.UUID) -> list[str]:
        r = self.client.get(f"/api/v1/access/users/{user_id}/permissions", headers=b.admin)
        assert r.status_code == 200, r.text
        return list(r.json()["effective"])

    def status(self, org_id: uuid.UUID) -> str:
        with owner_engine().connect() as conn:
            return str(
                conn.execute(
                    text("SELECT status FROM organisations WHERE id = :o"), {"o": org_id}
                ).scalar_one()
            )

    def audit(self, org_id: uuid.UUID) -> list[tuple[str, dict[str, object]]]:
        with owner_engine().connect() as conn:
            return [
                (r.action, r.data)
                for r in conn.execute(
                    text("SELECT action, data FROM audit_events WHERE org_id = :o ORDER BY id"),
                    {"o": org_id},
                )
            ]


@pytest.fixture(scope="module")
def acx(world: World) -> Iterator[Acx]:
    outbox = SimulatedMessenger()
    app = create_app(extra_packages=EXTRA, messaging=Messaging(email=outbox, sms=outbox))
    with TestClient(app) as client:
        yield Acx(client, world)


def put(acx: Acx, h: dict[str, str], path: str, body: dict[str, object]) -> int:
    return acx.client.put(f"/api/v1/access/{path}", json=body, headers=h).status_code


# -- initial Super Admin bootstrap --------------------------------------------------------


def test_registration_grants_nothing(acx: Acx) -> None:
    org_id, _, email = acx.pending_buyer()
    h = acx.login(email)
    assert acx.client.get("/api/v1/access/roles", headers=h).status_code == 403
    with tenant_session(org_id=org_id, org_kind=OrgKind.BUYER) as db:
        assert db.execute(text("SELECT count(*) FROM user_roles")).scalar_one() == 0


def test_activation_requires_initial_super_admin(acx: Acx) -> None:
    org_id, _, _ = acx.pending_buyer()
    r = acx.client.post(
        f"/api/v1/platform/organisations/{org_id}/activate", json={}, headers=acx.platform_admin()
    )
    assert r.status_code == 422 and acx.status(org_id) == "pending_activation"


def test_initial_admin_must_be_eligible_and_activation_is_atomic(acx: Acx) -> None:
    org_id, _, _ = acx.pending_buyer()
    _, other_user, _ = acx.pending_buyer()
    unverified, _ = acx.user(org_id, verified=False)
    disabled, _ = acx.user(org_id)
    with owner_engine().begin() as conn:
        conn.execute(text("UPDATE users SET status = 'disabled' WHERE id = :u"), {"u": disabled})
    platform = acx.platform_admin()
    for candidate in (other_user, unverified, disabled, uuid.uuid4()):
        assert acx.activate(org_id, candidate, platform) == 409
        assert acx.status(org_id) == "pending_activation"
    with owner_engine().connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM user_roles WHERE org_id = :o"), {"o": org_id}
            ).scalar_one()
            == 0
        )


def test_activation_appoints_super_admin_and_audits(acx: Acx) -> None:
    b = acx.buyer()
    assert acx.status(b.org_id) == "active"
    assert set(acx.perms(b, b.admin_id)) == {"access.manage", "organisations.configure"}
    actions = [a for a, _ in acx.audit(b.org_id)]
    assert actions.index("access.initial_super_admin_assigned") < actions.index(
        "organisation.activated"
    )


def test_platform_cannot_appoint_a_second_super_admin(acx: Acx) -> None:
    b = acx.buyer()
    second, _ = acx.user(b.org_id)
    assert acx.activate(b.org_id, second) == 409  # already active
    plat = acx.world.org(OrgKind.PLATFORM)
    with (
        pytest.raises(DBAPIError, match="already has a Super Admin"),
        tenant_session(org_id=plat.id, org_kind=OrgKind.PLATFORM) as db,
    ):
        db.execute(
            text("SELECT access_assign_initial_super_admin(:o, :u, :a)"),
            {"o": b.org_id, "u": second, "a": uuid.uuid4()},
        )


def test_bootstrap_function_refuses_tenant_context(acx: Acx) -> None:
    org_id, uid, _ = acx.pending_buyer()
    with (
        pytest.raises(DBAPIError, match="only be assigned by the platform"),
        tenant_session(org_id=org_id, org_kind=OrgKind.BUYER) as db,
    ):
        db.execute(
            text("SELECT access_assign_initial_super_admin(:o, :u, :u)"), {"o": org_id, "u": uid}
        )


def test_bootstrap_endpoints_need_both_platform_permissions(acx: Acx) -> None:
    org_id, uid, _ = acx.pending_buyer()
    plat = acx.world.org(OrgKind.PLATFORM)
    pid, email = acx.user(plat.id, kind=OrgKind.PLATFORM)
    with owner_engine().begin() as conn:  # holds organisations.manage only
        conn.execute(
            text(
                "INSERT INTO user_permission_overrides (org_id, user_id,"
                " permission_id, effect) VALUES (:o, :u, 'organisations.manage',"
                " 'grant')"
            ),
            {"o": plat.id, "u": pid},
        )
    assert acx.activate(org_id, uid, acx.login(email)) == 403


# -- an active organisation always keeps a Super Admin ------------------------------------


def test_last_super_admin_cannot_be_removed(acx: Acx) -> None:
    b = acx.buyer()
    manager, mh = acx.member(b)
    with owner_engine().begin() as conn:
        for p in ("access.manage", "organisations.configure"):
            conn.execute(
                text(
                    "INSERT INTO user_permission_overrides (org_id, user_id,"
                    " permission_id, effect) VALUES (:o, :u, :p, 'grant')"
                ),
                {"o": b.org_id, "u": manager, "p": p},
            )
    r = acx.client.put(f"/api/v1/access/users/{b.admin_id}/roles", json={"roles": []}, headers=mh)
    assert r.status_code == 409 and "last Super Admin" in r.text


def test_database_refuses_removing_last_super_admin_even_as_owner(acx: Acx) -> None:
    b = acx.buyer()
    with (
        pytest.raises(DBAPIError, match="must keep at least one Super Admin"),
        owner_engine().begin() as conn,
    ):
        conn.execute(text("DELETE FROM user_roles WHERE org_id = :o"), {"o": b.org_id})


def test_concurrent_removal_of_both_super_admins_is_refused(acx: Acx) -> None:
    b = acx.buyer()
    second, _ = acx.member(b, "super_admin")
    c1, c2 = owner_engine().connect(), owner_engine().connect()
    t1, t2 = c1.begin(), c2.begin()
    try:
        c1.execute(text("DELETE FROM user_roles WHERE user_id = :u"), {"u": b.admin_id})
        c2.execute(text("DELETE FROM user_roles WHERE user_id = :u"), {"u": second})
        t1.commit()
        with pytest.raises(DBAPIError, match="must keep at least one Super Admin"):
            t2.commit()
    finally:
        c1.close()
        c2.close()
    with owner_engine().connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM user_roles WHERE org_id = :o"
                    " AND role_code = 'super_admin'"
                ),
                {"o": b.org_id},
            ).scalar_one()
            == 1
        )


# -- isolation ------------------------------------------------------------------------------


def test_platform_admin_cannot_access_buyer_private_data(acx: Acx) -> None:
    b = acx.buyer()
    member, _ = acx.member(b)
    platform = acx.platform_admin()
    for path in (
        "/api/v1/access/roles",
        f"/api/v1/access/users/{member}/permissions",
        "/api/v1/organisation",
    ):
        assert acx.client.get(path, headers=platform).status_code == 404
    assert (
        acx.client.put(
            f"/api/v1/access/users/{member}/roles", json={"roles": ["ceo"]}, headers=platform
        ).status_code
        == 404
    )
    plat = acx.world.org(OrgKind.PLATFORM)
    with tenant_session(org_id=plat.id, org_kind=OrgKind.PLATFORM) as db:
        for table in ("user_roles", "user_permission_overrides", "user_scopes", "users"):
            n = db.execute(
                text(f"SELECT count(*) FROM {table} WHERE org_id = :o"),  # noqa: S608
                {"o": b.org_id},
            ).scalar_one()
            assert n == 0


def test_super_admin_cannot_reach_another_organisation(acx: Acx) -> None:
    a, b = acx.buyer(), acx.buyer()
    target, _ = acx.member(b)
    assert (
        acx.client.get(f"/api/v1/access/users/{target}/permissions", headers=a.admin).status_code
        == 404
    )
    assert put(acx, a.admin, f"users/{target}/roles", {"roles": ["ceo"]}) == 404
    assert put(acx, a.admin, f"users/{target}/overrides", {"grant": [], "deny": []}) == 404
    assert put(acx, a.admin, f"users/{b.admin_id}/scopes", {"scopes": []}) == 404


def test_vendor_cannot_reach_buyer_administration(acx: Acx) -> None:
    vendor = acx.world.org(OrgKind.VENDOR, status="active")
    vid, email = acx.user(vendor.id, kind=OrgKind.VENDOR)
    with owner_engine().begin() as conn:  # even with the permission forced in
        conn.execute(
            text(
                "INSERT INTO user_permission_overrides (org_id, user_id, permission_id,"
                " effect) VALUES (:o, :u, 'access.manage', 'grant')"
            ),
            {"o": vendor.id, "u": vid},
        )
    h = acx.login(email)
    assert acx.client.get("/api/v1/access/roles", headers=h).status_code == 404
    assert acx.client.get("/api/v1/organisation", headers=h).status_code == 404


# -- deny by default, overrides, defaults, inheritance -----------------------------------


def test_deny_by_default(acx: Acx) -> None:
    b = acx.buyer()
    with owner_engine().connect() as conn:
        defaults = {
            (r.role_code, r.permission_id)
            for r in conn.execute(
                text("SELECT role_code, permission_id FROM role_default_permissions")
            )
        }
    assert defaults == {
        ("platform_administrator", "organisations.manage"),
        ("platform_administrator", "entitlements.manage"),
        ("platform_administrator", "access.assign_initial_admin"),
        ("super_admin", "organisations.configure"),
        ("super_admin", "access.manage"),
    }
    nobody, h = acx.member(b)
    assert acx.perms(b, nobody) == []
    roles = acx.client.get("/api/v1/access/roles", headers=b.admin).json()
    for role in roles:
        if role["code"] != "super_admin":
            assert role["default_permissions"] == [], role["code"]
    everyone, _ = acx.member(b, *(r["code"] for r in roles if r["code"] != "super_admin"))
    assert acx.perms(b, everyone) == []
    assert acx.client.get("/api/v1/access/roles", headers=h).status_code == 403


def test_overrides_grant_and_deny_wins(acx: Acx) -> None:
    b = acx.buyer()
    user, h = acx.member(b)
    assert (
        put(acx, b.admin, f"users/{user}/overrides", {"grant": ["organisations.configure"]}) == 204
    )
    r = acx.client.patch("/api/v1/organisation/rules", json={"min_quotations": 3}, headers=h)
    assert r.status_code == 200
    second_admin, h2 = acx.member(b, "super_admin")
    assert "access.manage" in acx.perms(b, second_admin)
    assert put(acx, b.admin, f"users/{second_admin}/overrides", {"deny": ["access.manage"]}) == 204
    assert "access.manage" not in acx.perms(b, second_admin)
    assert acx.client.get("/api/v1/access/roles", headers=h2).status_code == 403


def test_company_designation_defaults_are_per_organisation(acx: Acx) -> None:
    a, b = acx.buyer(), acx.buyer()
    pm_a, _ = acx.member(a, "procurement_manager")
    pm_b, _ = acx.member(b, "procurement_manager")
    assert (
        put(
            acx,
            a.admin,
            "roles/procurement_manager/permissions",
            {"grant": ["organisations.configure"]},
        )
        == 204
    )
    assert acx.perms(a, pm_a) == ["organisations.configure"]
    assert acx.perms(b, pm_b) == []


def test_inheritance_only_when_configured(acx: Acx) -> None:
    b = acx.buyer()
    store, _ = acx.member(b, "store_manager")
    put(
        acx,
        b.admin,
        "roles/procurement_manager/permissions",
        {"grant": ["organisations.configure"]},
    )
    assert acx.perms(b, store) == []
    assert (
        put(acx, b.admin, "roles/store_manager/inherits", {"inherits": ["procurement_manager"]})
        == 204
    )
    assert acx.perms(b, store) == ["organisations.configure"]
    assert (
        put(acx, b.admin, "roles/procurement_manager/inherits", {"inherits": ["store_manager"]})
        == 409
    )
    assert put(acx, b.admin, "roles/ceo/inherits", {"inherits": ["super_admin"]}) == 403
    assert put(acx, b.admin, "roles/store_manager/inherits", {"inherits": []}) == 204
    assert acx.perms(b, store) == []


# -- scopes -----------------------------------------------------------------------------------


def test_scopes_deny_by_default(acx: Acx) -> None:
    b = acx.buyer()
    acx.world.entitle(Org(b.org_id, OrgKind.BUYER), "refmod.basic")
    p, q = uuid.uuid4(), uuid.uuid4()
    user, h = acx.member(b)
    url = "/api/v1/refmod/projects/{}/summary"
    assert acx.client.get(url.format(p), headers=h).status_code == 404
    assert (
        put(acx, b.admin, f"users/{user}/scopes", {"scopes": [{"type": "project", "id": str(p)}]})
        == 204
    )
    assert acx.client.get(url.format(p), headers=h).status_code == 200
    assert acx.client.get(url.format(q), headers=h).status_code == 404
    assert (
        put(acx, b.admin, f"users/{user}/scopes", {"scopes": [{"type": "department", "id": None}]})
        == 204
    )
    assert acx.client.get(url.format(p), headers=h).status_code == 404  # department scope only
    assert (
        put(acx, b.admin, f"users/{user}/scopes", {"scopes": [{"type": "project", "id": None}]})
        == 204
    )
    assert acx.client.get(url.format(q), headers=h).status_code == 200
    assert acx.client.get(url.format(q), headers=b.admin).status_code == 200  # Super Admin: all


# -- privilege escalation ---------------------------------------------------------------------


def test_nobody_changes_their_own_access(acx: Acx) -> None:
    b = acx.buyer()
    for path, body in (
        (f"users/{b.admin_id}/roles", {"roles": ["super_admin", "ceo"]}),
        (f"users/{b.admin_id}/overrides", {"grant": [], "deny": []}),
        (f"users/{b.admin_id}/scopes", {"scopes": []}),
        ("roles/super_admin/permissions", {"grant": [], "revoke": []}),
        ("roles/super_admin/inherits", {"inherits": []}),
    ):
        assert put(acx, b.admin, path, body) == 403, path


def test_cannot_grant_or_assign_beyond_own_permissions(acx: Acx) -> None:
    b = acx.buyer()
    manager, mh = acx.member(b)
    put(acx, b.admin, f"users/{manager}/overrides", {"grant": ["access.manage"]})
    target, _ = acx.member(b)
    assert put(acx, mh, f"users/{target}/overrides", {"grant": ["organisations.configure"]}) == 403
    assert put(acx, mh, f"users/{target}/roles", {"roles": ["super_admin"]}) == 403
    assert put(acx, mh, "roles/ceo/permissions", {"grant": ["organisations.configure"]}) == 403
    assert put(acx, mh, f"users/{target}/overrides", {"grant": ["access.manage"]}) == 204
    assert put(acx, mh, f"users/{target}/roles", {"roles": ["ceo"]}) == 204  # ceo has no perms


def test_platform_only_and_unknown_permissions_refused(acx: Acx) -> None:
    b = acx.buyer()
    target, _ = acx.member(b)
    for perm in ("entitlements.manage", "organisations.manage", "access.assign_initial_admin"):
        assert put(acx, b.admin, f"users/{target}/overrides", {"grant": [perm]}) == 403
        assert put(acx, b.admin, "roles/ceo/permissions", {"grant": [perm]}) == 403
    assert put(acx, b.admin, f"users/{target}/overrides", {"grant": ["made.up"]}) == 409
    assert put(acx, b.admin, f"users/{target}/roles", {"roles": ["platform_administrator"]}) == 409
    assert put(acx, b.admin, f"users/{target}/roles", {"roles": ["vendor"]}) == 409


def test_platform_only_permissions_never_effective_in_a_tenant(acx: Acx) -> None:
    b = acx.buyer()
    user, h = acx.member(b)
    with owner_engine().begin() as conn:  # bypassing the API on purpose
        conn.execute(
            text(
                "INSERT INTO user_permission_overrides (org_id, user_id, permission_id,"
                " effect) VALUES (:o, :u, 'entitlements.manage', 'grant')"
            ),
            {"o": b.org_id, "u": user},
        )
    assert "entitlements.manage" not in acx.perms(b, user)
    org2 = acx.world.org()
    r = acx.client.post(
        f"/api/v1/platform/organisations/{org2.id}/entitlements/grant",
        json={"capabilities": ["refmod.basic"]},
        headers=h,
    )
    assert r.status_code == 404


def test_super_admin_role_keeps_protected_permissions(acx: Acx) -> None:
    b = acx.buyer()
    manager, mh = acx.member(b)
    put(
        acx,
        b.admin,
        f"users/{manager}/overrides",
        {"grant": ["access.manage", "organisations.configure"]},
    )
    assert put(acx, mh, "roles/super_admin/permissions", {"revoke": ["access.manage"]}) == 409


def test_stale_principal_cannot_grant_after_losing_permission(acx: Acx) -> None:
    """A principal object that still claims a permission it has lost in the database
    cannot grant it: the change re-resolves the actor's permissions in its transaction."""
    from app.core.errors import Forbidden
    from app.core.principal import Principal
    from app.platform.access import service

    b = acx.buyer()
    manager, _ = acx.member(b)
    put(acx, b.admin, f"users/{manager}/overrides", {"grant": ["access.manage"]})
    target, _ = acx.member(b)
    stale = Principal(
        manager, b.org_id, OrgKind.BUYER, frozenset({"access.manage", "organisations.configure"})
    )
    with (
        pytest.raises(Forbidden),
        tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER, user_id=manager) as db,
    ):
        service.set_overrides(
            db, stale, user_id=target, grant={"organisations.configure"}, deny=set()
        )


# -- audit ----------------------------------------------------------------------------------


def test_every_permission_change_is_audited_with_before_and_after(acx: Acx) -> None:
    b = acx.buyer()
    user, _ = acx.member(b)
    put(acx, b.admin, f"users/{user}/roles", {"roles": ["ceo"]})
    put(
        acx,
        b.admin,
        f"users/{user}/overrides",
        {"grant": ["organisations.configure"], "deny": ["access.manage"]},
    )
    put(acx, b.admin, "roles/ceo/permissions", {"grant": ["organisations.configure"]})
    put(acx, b.admin, "roles/store_manager/inherits", {"inherits": ["ceo"]})
    put(acx, b.admin, f"users/{user}/scopes", {"scopes": [{"type": "site", "id": None}]})
    events = dict(acx.audit(b.org_id))
    assert events["access.roles_changed"]["after"] == ["ceo"]
    assert events["access.overrides_changed"]["after"] == {
        "organisations.configure": "grant",
        "access.manage": "deny",
    }
    assert events["access.role_defaults_changed"]["after"] == ["organisations.configure"]
    assert events["access.inheritance_changed"]["after"] == ["ceo"]
    assert events["access.scopes_changed"]["after"] == [["site", "None"]]
    with pytest.raises(DBAPIError):
        with owner_engine().begin() as conn:
            conn.execute(
                text("UPDATE audit_events SET data = '{}' WHERE org_id = :o"), {"o": b.org_id}
            )


def test_explanation_shows_sources(acx: Acx) -> None:
    b = acx.buyer()
    user, _ = acx.member(b, "ceo")
    put(acx, b.admin, "roles/ceo/permissions", {"grant": ["organisations.configure"]})
    put(acx, b.admin, f"users/{user}/overrides", {"deny": ["organisations.configure"]})
    e = acx.client.get(f"/api/v1/access/users/{user}/permissions", headers=b.admin).json()
    assert e["roles"] == ["ceo"]
    assert e["from_roles"] == {"ceo": ["organisations.configure"]}
    assert e["denied_overrides"] == ["organisations.configure"] and e["effective"] == []
