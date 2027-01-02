"""requisitions: the store it is for

A requisition said where it was needed only in words. Department Views counts requisitions per
store and shows each store what is on its way, so the store itself is kept too. It is
Inventory & Assets' record, which a company may not have: no foreign key, and empty is allowed.

Revision ID: req_0006
Revises: req_0005
Create Date: 2027-01-02
"""

from alembic import op

revision = "req_0006"
down_revision = "req_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE requisitions ADD COLUMN store_id uuid")


def downgrade() -> None:
    op.execute("ALTER TABLE requisitions DROP COLUMN store_id")
