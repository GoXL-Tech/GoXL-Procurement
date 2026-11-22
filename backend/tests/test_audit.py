"""Audit log is append-only and tenant-scoped."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind
from app.platform.audit.public import record
from tests.conftest import World


def test_app_role_cannot_update_or_delete_audit(world: World) -> None:
    org = world.org()
    with tenant_session(org_id=org.id, org_kind=OrgKind.BUYER) as db:
        record(db, org_id=org.id, action="test.event")
    for stmt in ("UPDATE audit_events SET action = 'x'", "DELETE FROM audit_events"):
        with pytest.raises(DBAPIError, match="permission denied"):
            with tenant_session(org_id=org.id, org_kind=OrgKind.BUYER) as db:
                db.execute(text(stmt))


def test_even_owner_cannot_rewrite_audit(world: World) -> None:
    for stmt in (
        "UPDATE audit_events SET action = 'x'",
        "DELETE FROM audit_events",
        "TRUNCATE audit_events",
    ):
        with pytest.raises(DBAPIError, match="append-only"):
            with owner_engine().begin() as conn:
                conn.execute(text(stmt))


def test_tenant_cannot_read_or_forge_other_tenants_audit(world: World) -> None:
    a, b = world.org(), world.org()
    with tenant_session(org_id=a.id, org_kind=OrgKind.BUYER) as db:
        record(db, org_id=a.id, action="a.only")
    with tenant_session(org_id=b.id, org_kind=OrgKind.BUYER) as db:
        assert db.execute(text("SELECT count(*) FROM audit_events")).scalar_one() == 0
    with pytest.raises(DBAPIError, match="row-level security"):
        with tenant_session(org_id=b.id, org_kind=OrgKind.BUYER) as db:
            record(db, org_id=a.id, action="forged")
