"""bulk_orders: the requisition a call-off answers

A site asks as it always does; when a bulk order already covers the material, Procurement
calls it off instead of sending an RFQ. One live call-off per requisition.

Revision ID: bo_0004
Revises: bo_0003
Create Date: 2026-12-31
"""

from alembic import op

revision = "bo_0004"
down_revision = "bo_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE bulk_call_offs ADD COLUMN requisition_id uuid;
        CREATE UNIQUE INDEX uq_bulk_call_offs_requisition
          ON bulk_call_offs (requisition_id) WHERE cancelled_at IS NULL;
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE bulk_call_offs DROP COLUMN requisition_id")
