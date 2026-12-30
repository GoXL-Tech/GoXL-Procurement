"""purchase_orders: who closed an order, and why

`status` and `closed_at` were there from the start; nothing could set them until now.

Revision ID: po_0005
Revises: po_0004
Create Date: 2026-12-30
"""

from alembic import op

revision = "po_0005"
down_revision = "po_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE purchase_orders ADD COLUMN closed_by uuid,"
        " ADD COLUMN close_reason varchar(500);"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE purchase_orders DROP COLUMN closed_by, DROP COLUMN close_reason;")
