"""core: RLS helper functions and the transactional outbox

Revision ID: core_0001
Revises:
Create Date: 2026-11-22
"""

from alembic import op

from app.core.sql import FUNCTIONS_SQL, TENANT, enable_rls, grant_app

revision = "core_0001"
down_revision = None
branch_labels = ("core",)
depends_on = None


def upgrade() -> None:
    op.execute(FUNCTIONS_SQL)
    op.execute(
        """
        CREATE TABLE outbox_events (
          id bigserial PRIMARY KEY,
          org_id uuid NOT NULL,
          module varchar(64) NOT NULL,
          event_type varchar(128) NOT NULL,
          event_version integer NOT NULL,
          payload jsonb NOT NULL,
          occurred_at timestamptz NOT NULL DEFAULT now(),
          published_at timestamptz
        );
        CREATE INDEX ix_outbox_unpublished ON outbox_events (id) WHERE published_at IS NULL;
        """
    )
    op.execute(
        enable_rls(
            "outbox_events",
            {
                "outbox_tenant_insert": ("INSERT", TENANT),
                "outbox_tenant_select": ("SELECT", TENANT),
            },
        )
    )
    op.execute(grant_app("outbox_events", ["SELECT", "INSERT"]))
    op.execute("GRANT USAGE ON SEQUENCE outbox_events_id_seq TO goxl_app;")


def downgrade() -> None:
    op.execute("DROP TABLE outbox_events")
    op.execute("DROP FUNCTION app_forbid_change(), app_is_platform(), app_current_org()")
