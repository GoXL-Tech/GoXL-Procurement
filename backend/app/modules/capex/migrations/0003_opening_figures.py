"""capex: what a project had bought before this system was used

One row per project, typed in once when the company starts: how many orders, their value by
month, what had arrived and what was saved against the tender. Only totals, because the
orders themselves stay where they were made.

Revision ID: cpx_0003
Revises: cpx_0002
Create Date: 2026-12-31
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "cpx_0003"
down_revision = "cpx_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE capex_openings (
          project_id uuid PRIMARY KEY REFERENCES projects (id),
          org_id uuid NOT NULL REFERENCES organisations (id),
          orders integer NOT NULL CHECK (orders >= 0),
          committed_paise bigint NOT NULL CHECK (committed_paise >= 0),
          received_paise bigint NOT NULL CHECK (received_paise >= 0),
          -- below zero when the orders cost more than the tender allowed.
          saving_paise bigint NOT NULL,
          by_month jsonb NOT NULL CHECK (jsonb_typeof(by_month) = 'array'),
          updated_by uuid NOT NULL,
          updated_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_capex_openings_org ON capex_openings (org_id);
        """
    )
    op.execute(enable_rls("capex_openings", {"capex_openings_tenant": ("ALL", TENANT)}))
    op.execute(grant_app("capex_openings", ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    op.execute("DROP TABLE capex_openings")
