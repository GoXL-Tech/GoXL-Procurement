"""Every table holding organisation data has forced RLS; the app role cannot bypass it."""

from __future__ import annotations

from sqlalchemy import text

from app.core.db import owner_engine
from tests.conftest import World

# Tables deliberately without RLS: no tenant data, and the app role may only read them.
NO_RLS_ALLOWED = {
    "alembic_version",
    "registry_modules",
    "registry_capabilities",
    "rule_presets",
    "business_model_profiles",
    "system_roles",
    "role_default_permissions",
}


def test_all_tables_have_forced_rls_unless_allow_listed(world: World) -> None:
    with owner_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class"
                " WHERE relkind = 'r' AND relnamespace = 'public'::regnamespace"
            )
        ).all()
    missing = [
        r.relname
        for r in rows
        if r.relname not in NO_RLS_ALLOWED and not (r.relrowsecurity and r.relforcerowsecurity)
    ]
    assert missing == []


def test_every_org_id_table_has_rls(world: World) -> None:
    with owner_engine().connect() as conn:
        tables = conn.execute(
            text(
                "SELECT c.relname, c.relrowsecurity FROM pg_class c"
                " JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'org_id'"
                " WHERE c.relkind = 'r' AND c.relnamespace = 'public'::regnamespace"
            )
        ).all()
    assert tables and all(t.relrowsecurity for t in tables)


def test_allow_listed_tables_are_read_only_for_app(world: World) -> None:
    with owner_engine().connect() as conn:
        privs = conn.execute(
            text(
                "SELECT table_name, privilege_type FROM information_schema.role_table_grants"
                " WHERE grantee = 'goxl_app' AND table_name = ANY(:t)"
            ),
            {"t": sorted(NO_RLS_ALLOWED - {"alembic_version"})},
        ).all()
    assert {p.privilege_type for p in privs} == {"SELECT"}


def test_app_role_is_not_owner_superuser_or_bypassrls(world: World) -> None:
    with owner_engine().connect() as conn:
        role = conn.execute(
            text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'goxl_app'")
        ).one()
        owners = set(
            conn.execute(
                text("SELECT DISTINCT tableowner FROM pg_tables WHERE schemaname = 'public'")
            ).scalars()
        )
    assert not role.rolsuper and not role.rolbypassrls
    assert "goxl_app" not in owners
