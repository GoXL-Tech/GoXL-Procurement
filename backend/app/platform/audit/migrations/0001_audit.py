"""audit_events: append-only

Revision ID: audit_0001
Revises:
Create Date: 2026-11-22
"""

from alembic import op

from app.core.sql import TENANT, TENANT_OR_PLATFORM, enable_rls, grant_app

revision = "audit_0001"
down_revision = None
branch_labels = ("audit",)
depends_on = "core_0001"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE audit_events (
          id bigserial PRIMARY KEY,
          org_id uuid NOT NULL,
          actor_user_id uuid,
          actor_org_id uuid,
          action varchar(128) NOT NULL,
          subject_type varchar(64),
          subject_id varchar(64),
          data jsonb NOT NULL DEFAULT '{}'::jsonb,
          occurred_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_audit_events_org_time ON audit_events (org_id, occurred_at DESC);
        CREATE TRIGGER audit_events_append_only
          BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_events
          FOR EACH STATEMENT EXECUTE FUNCTION app_forbid_change();
        """
    )
    # Tenants read their own events; the platform context may write events about any
    # organisation (e.g. "entitlements changed") but reads only its own.
    op.execute(
        enable_rls(
            "audit_events",
            {
                "audit_tenant_select": ("SELECT", TENANT),
                "audit_insert": ("INSERT", TENANT_OR_PLATFORM),
            },
        )
    )
    # No UPDATE or DELETE grant: the application role cannot alter history.
    op.execute(grant_app("audit_events", ["SELECT", "INSERT"]))
    op.execute("GRANT USAGE ON SEQUENCE audit_events_id_seq TO goxl_app;")


def downgrade() -> None:
    op.execute("DROP TABLE audit_events")
