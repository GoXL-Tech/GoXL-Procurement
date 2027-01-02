"""service orders: labour only or with material, and the requisition an order answers

A Project Manager may give an approved service requisition straight to an approved
contractor. The order still goes through the order approval; the requisition then counts as
answered and is not offered for an RFQ as well.

Revision ID: so_0006
Revises: so_0005
Create Date: 2027-01-02
"""

from alembic import op

revision = "so_0006"
down_revision = "so_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE service_orders
          ADD COLUMN work_type varchar(16)
            CONSTRAINT ck_service_orders_work_type
            CHECK (work_type IN ('labour_only', 'with_material')),
          ADD COLUMN requisition_id uuid;
        CREATE UNIQUE INDEX uq_service_orders_requisition ON service_orders (requisition_id)
          WHERE requisition_id IS NOT NULL AND status NOT IN ('cancelled', 'rejected');
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX uq_service_orders_requisition")
    op.execute("ALTER TABLE service_orders DROP COLUMN work_type, DROP COLUMN requisition_id")
