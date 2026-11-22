"""registry catalogue, packages, organisation entitlements and capability switches

Revision ID: ent_0001
Revises:
Create Date: 2026-11-22
"""

from alembic import op

from app.core.sql import TENANT, TENANT_OR_PLATFORM, enable_rls, grant_app

revision = "ent_0001"
down_revision = None
branch_labels = ("entitlements",)
depends_on = ("org_0001", "audit_0001")


def upgrade() -> None:
    op.execute(
        """
        -- Catalogue synchronised from module manifests by `python -m app.cli sync-registry`
        -- (owner role). The application role can only read it.
        CREATE TABLE registry_modules (
          id varchar(64) PRIMARY KEY,
          name varchar(200) NOT NULL,
          kind varchar(16) NOT NULL CHECK (kind IN ('platform', 'optional')),
          version varchar(32) NOT NULL,
          installed boolean NOT NULL DEFAULT true
        );
        CREATE TABLE registry_capabilities (
          id varchar(128) PRIMARY KEY,
          module_id varchar(64) NOT NULL REFERENCES registry_modules (id),
          name varchar(200) NOT NULL,
          installed boolean NOT NULL DEFAULT true
        );
        CREATE TABLE packages (
          id uuid PRIMARY KEY,
          code varchar(64) NOT NULL UNIQUE,
          name varchar(200) NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE TABLE package_capabilities (
          package_id uuid NOT NULL REFERENCES packages (id) ON DELETE CASCADE,
          capability_id varchar(128) NOT NULL REFERENCES registry_capabilities (id),
          PRIMARY KEY (package_id, capability_id)
        );
        -- What an organisation is licensed for. Always stored dependency-closed.
        CREATE TABLE organisation_entitlements (
          org_id uuid NOT NULL REFERENCES organisations (id),
          capability_id varchar(128) NOT NULL REFERENCES registry_capabilities (id),
          source varchar(80) NOT NULL,
          granted_by uuid,
          granted_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (org_id, capability_id)
        );
        -- What an organisation has chosen to switch off (can hide, never grant).
        CREATE TABLE organisation_capability_settings (
          org_id uuid NOT NULL REFERENCES organisations (id),
          capability_id varchar(128) NOT NULL REFERENCES registry_capabilities (id),
          enabled boolean NOT NULL,
          updated_by uuid,
          updated_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (org_id, capability_id)
        );
        """
    )
    for table in ("registry_modules", "registry_capabilities"):
        op.execute(grant_app(table, ["SELECT"]))
    for table in ("packages", "package_capabilities"):
        # Platform catalogue: no org_id; readable by everyone, writable only in platform
        # context.
        op.execute(
            enable_rls(
                table,
                {
                    f"{table}_select": ("SELECT", "true"),
                    f"{table}_platform_write": ("ALL", "app_is_platform()"),
                },
            )
        )
        op.execute(grant_app(table, ["SELECT", "INSERT", "UPDATE", "DELETE"]))
    # Entitlements: tenant may read its own; only the platform context may change them.
    op.execute(
        enable_rls(
            "organisation_entitlements",
            {
                "ent_select": ("SELECT", TENANT_OR_PLATFORM),
                "ent_platform_insert": ("INSERT", "app_is_platform()"),
                "ent_platform_delete": ("DELETE", "app_is_platform()"),
            },
        )
    )
    op.execute(grant_app("organisation_entitlements", ["SELECT", "INSERT", "DELETE"]))
    # Capability switches: managed by the organisation itself.
    op.execute(
        enable_rls(
            "organisation_capability_settings",
            {"ocs_tenant": ("ALL", TENANT)},
        )
    )
    op.execute(
        grant_app("organisation_capability_settings", ["SELECT", "INSERT", "UPDATE", "DELETE"])
    )


def downgrade() -> None:
    op.execute(
        "DROP TABLE organisation_capability_settings, organisation_entitlements,"
        " package_capabilities, packages, registry_capabilities, registry_modules"
    )
