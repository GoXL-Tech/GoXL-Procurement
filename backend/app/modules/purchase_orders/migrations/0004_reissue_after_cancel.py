"""purchase_orders: an RFQ can be awarded again after its order is cancelled

An RFQ has one award row, reused when it is awarded again, so "one order per award" meant
that after a cancelled order the second award could never raise one. The guarantee that a
repeated delivery raises nothing new moves to the approval, of which every award decision
has its own; and an award still has at most one order that is not cancelled.

Revision ID: po_0004
Revises: po_0003
Create Date: 2026-12-30
"""

from alembic import op

revision = "po_0004"
down_revision = "po_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE purchase_orders DROP CONSTRAINT uq_po_award;
        ALTER TABLE purchase_orders ADD CONSTRAINT uq_po_approval UNIQUE (approval_id);
        CREATE UNIQUE INDEX uq_po_live_award ON purchase_orders (award_id)
          WHERE status <> 'cancelled';
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP INDEX uq_po_live_award;
        ALTER TABLE purchase_orders DROP CONSTRAINT uq_po_approval;
        ALTER TABLE purchase_orders ADD CONSTRAINT uq_po_award UNIQUE (award_id);
        """
    )
