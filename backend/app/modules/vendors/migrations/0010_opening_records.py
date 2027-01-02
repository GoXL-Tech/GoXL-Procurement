"""vendors: how a vendor had performed before this system was used

Revision ID: ven_0010
Revises: ven_0009
Create Date: 2026-12-31
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "ven_0010"
down_revision = "ven_0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE vendor_opening_records (
          org_id uuid NOT NULL REFERENCES organisations (id),
          vendor_org_id uuid NOT NULL REFERENCES organisations (id),
          orders integer NOT NULL CHECK (orders > 0),
          price_pct integer NOT NULL CHECK (price_pct BETWEEN 0 AND 100),
          delivery_pct integer NOT NULL CHECK (delivery_pct BETWEEN 0 AND 100),
          quality_pct integer NOT NULL CHECK (quality_pct BETWEEN 0 AND 100),
          terms_pct integer NOT NULL CHECK (terms_pct BETWEEN 0 AND 100),
          on_time_pct integer NOT NULL CHECK (on_time_pct BETWEEN 0 AND 100),
          updated_by uuid NOT NULL,
          updated_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (org_id, vendor_org_id)
        );
        """
    )
    op.execute(
        enable_rls("vendor_opening_records", {"vendor_opening_records_tenant": ("ALL", TENANT)})
    )
    op.execute(grant_app("vendor_opening_records", ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    op.execute("DROP TABLE vendor_opening_records")
