"""bulk_orders: a call-off whose order was cancelled gives its quantity back

bulk_call_offs.cancelled_at is set when the call-off's purchase order is cancelled, or could
not be issued. Such a call-off stays in the list but no longer counts against its site.

Revision ID: bo_0002
Revises: bo_0001
Create Date: 2026-12-30
"""

from alembic import op

revision = "bo_0002"
down_revision = "bo_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE bulk_call_offs ADD COLUMN cancelled_at timestamptz;")


def downgrade() -> None:
    op.execute("ALTER TABLE bulk_call_offs DROP COLUMN cancelled_at;")
