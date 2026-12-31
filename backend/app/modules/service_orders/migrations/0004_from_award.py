"""service_orders: an order can come from an approved award

- service_orders.award_approval_id: the approval that made it, unique, so the same award
  never makes two orders. Empty on an order raised directly.
- service_orders.source_reference: the RFQ number it came from.
- service_order_lines.item_id may be empty: awarded work is described in the requisition's
  own words, not picked from the Service Master.

Revision ID: so_0004
Revises: so_0003
Create Date: 2026-12-30
"""

from alembic import op

revision = "so_0004"
down_revision = "so_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE service_orders
          ADD COLUMN award_approval_id uuid,
          ADD COLUMN source_reference varchar(40),
          ADD CONSTRAINT uq_service_orders_award UNIQUE (award_approval_id);
        ALTER TABLE service_order_lines ALTER COLUMN item_id DROP NOT NULL;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE service_order_lines ALTER COLUMN item_id SET NOT NULL;
        ALTER TABLE service_orders
          DROP CONSTRAINT uq_service_orders_award,
          DROP COLUMN source_reference,
          DROP COLUMN award_approval_id;
        """
    )
