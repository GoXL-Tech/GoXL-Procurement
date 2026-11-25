"""Shared harness for access-control tests: real sessions, real permission resolver."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind
from app.platform.identity.public import VerifiedContact, create_user
from tests.conftest import World

PW = "an adequately long password"


def super_admin_permissions() -> set[str]:
    """Founder decision 25 Nov 2026: a Super Admin holds every company-level permission of
    the installed modules (not platform-only or vendor-only ones)."""
    from app.core.registry_state import get_registry

    return {
        p
        for p, spec in get_registry().permissions().items()
        if not (spec.platform_only or spec.vendor_only)
    }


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


def put(acx: Acx, h: dict[str, str], path: str, body: dict[str, object]) -> int:
    return acx.client.put(f"/api/v1/access/{path}", json=body, headers=h).status_code
