"""service_orders: the company's standard TDS and retention (founder, S1 / S2, 10 Dec 2026)

- service_order_standards: one row per company - the standard TDS section and rate
  (the prototype's choices: 1% individual / HUF contractor and 2% company / firm
  contractor under section 194C, 10% professional / technical fees under 194J, or none)
  and the standard retention %. No row = not set yet: then no service order can be
  released.
- service_orders.tds_section: the TDS choice of each order (filled from its rate for the
  orders already there).

Revision ID: so_0003
Revises: so_0002
Create Date: 2026-12-10
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "so_0003"
down_revision = "so_0002"
branch_labels = None
depends_on = None

SECTIONS = "('194C_individual', '194C_company', '194J', 'none')"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE service_order_standards (
          org_id uuid PRIMARY KEY REFERENCES organisations (id),
          tds_section varchar(20) NOT NULL CHECK (tds_section IN {SECTIONS}),
          tds_bp integer NOT NULL CHECK (tds_bp BETWEEN 0 AND 3000),
          retention_bp integer NOT NULL CHECK (retention_bp BETWEEN 0 AND 2500),
          updated_by uuid NOT NULL,
          updated_at timestamptz NOT NULL DEFAULT now()
        );
        ALTER TABLE service_orders
          ADD COLUMN tds_section varchar(20) CHECK (tds_section IN {SECTIONS});
        UPDATE service_orders SET tds_section = CASE tds_bp
          WHEN 0 THEN 'none' WHEN 100 THEN '194C_individual' WHEN 200 THEN '194C_company'
          WHEN 1000 THEN '194J' END;
        """
    )
    op.execute(
        enable_rls(
            "service_order_standards",
            {
                "service_order_standards_tenant_select": ("SELECT", TENANT),
                "service_order_standards_tenant_insert": ("INSERT", TENANT),
                "service_order_standards_tenant_update": ("UPDATE", TENANT),
            },
        )
    )
    op.execute(grant_app("service_order_standards", ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    op.execute("ALTER TABLE service_orders DROP COLUMN tds_section;")
    op.execute("DROP TABLE service_order_standards;")
