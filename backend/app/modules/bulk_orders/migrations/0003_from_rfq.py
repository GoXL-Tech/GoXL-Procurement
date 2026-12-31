"""bulk_orders: an order that came from an RFQ

The RFQ it was awarded on, and the approval that awarded it - unique, so a decision delivered
twice makes one order.

Revision ID: bo_0003
Revises: bo_0002
Create Date: 2026-12-30
"""

from alembic import op

revision = "bo_0003"
down_revision = "bo_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE bulk_orders
          ADD COLUMN rfq_id uuid,
          ADD COLUMN rfq_number varchar(40),
          ADD COLUMN award_approval_id uuid,
          ADD CONSTRAINT uq_bulk_orders_award UNIQUE (award_approval_id);
        """
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE bulk_orders DROP COLUMN rfq_id, DROP COLUMN rfq_number,"
        " DROP COLUMN award_approval_id;"
    )
