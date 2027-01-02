"""service_orders: the equipment a contractor brings for an order

Revision ID: so_0005
Revises: so_0004
Create Date: 2026-12-31
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "so_0005"
down_revision = "so_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE service_order_equipment (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          order_id uuid NOT NULL REFERENCES service_orders (id),
          name varchar(120) NOT NULL CHECK (btrim(name) <> ''),
          spec varchar(200),
          owner varchar(10) NOT NULL CHECK (owner IN ('contractor', 'company')),
          qty integer NOT NULL CHECK (qty BETWEEN 1 AND 1000),
          registration varchar(40),
          rate_paise bigint CHECK (rate_paise >= 0),
          rate_unit varchar(30),
          from_date date,
          to_date date,
          added_by uuid NOT NULL,
          added_at timestamptz NOT NULL DEFAULT now(),
          CHECK (to_date IS NULL OR from_date IS NULL OR to_date >= from_date)
        );
        CREATE INDEX ix_service_order_equipment_order ON service_order_equipment (order_id);
        """
    )
    op.execute(
        enable_rls("service_order_equipment", {"service_order_equipment_tenant": ("ALL", TENANT)})
    )
    op.execute(grant_app("service_order_equipment", ["SELECT", "INSERT", "DELETE"]))


def downgrade() -> None:
    op.execute("DROP TABLE service_order_equipment")
