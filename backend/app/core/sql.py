"""SQL helpers shared by migrations: RLS policies and grants for the application role.

Every table that holds organisation data must call `enable_rls`; the RLS-coverage test
fails otherwise. Policies are always FORCEd so even the table owner is subject to them.
"""

from __future__ import annotations

from collections.abc import Sequence

APP_ROLE = "goxl_app"

# Read by RLS policies; set per transaction by app.core.db.set_tenant_context.
FUNCTIONS_SQL = """
CREATE OR REPLACE FUNCTION app_current_org() RETURNS uuid
  LANGUAGE sql STABLE AS $$ SELECT nullif(current_setting('app.org_id', true), '')::uuid $$;
CREATE OR REPLACE FUNCTION app_is_platform() RETURNS boolean
  LANGUAGE sql STABLE AS $$
    SELECT coalesce(current_setting('app.org_kind', true), '') = 'platform' $$;
CREATE OR REPLACE FUNCTION app_forbid_change() RETURNS trigger
  LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION '% is append-only', TG_TABLE_NAME; END $$;
"""

TENANT = "org_id = app_current_org()"
TENANT_OR_PLATFORM = "org_id = app_current_org() OR app_is_platform()"


def grant_app(table: str, privileges: Sequence[str]) -> str:
    return f"GRANT {', '.join(privileges)} ON {table} TO {APP_ROLE};"


def enable_rls(table: str, policies: dict[str, tuple[str, str]]) -> str:
    """policies: name -> (command, expression). command in SELECT/INSERT/UPDATE/DELETE/ALL."""
    parts = [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;",
    ]
    for name, (command, expr) in policies.items():
        clause = f"WITH CHECK ({expr})" if command == "INSERT" else f"USING ({expr})"
        if command in ("UPDATE", "ALL"):
            clause = f"USING ({expr}) WITH CHECK ({expr})"
        parts.append(f"CREATE POLICY {name} ON {table} FOR {command} TO {APP_ROLE} {clause};")
    return "\n".join(parts)
