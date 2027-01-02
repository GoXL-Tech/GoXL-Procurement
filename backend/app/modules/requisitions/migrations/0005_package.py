"""requisitions: several items asked for together

Each item stays a requisition of its own, with its own quantity, RFQ and order. Those asked
for on one form carry the id of the first one, and go to the approvers as one request.

Revision ID: req_0005
Revises: req_0004
Create Date: 2027-01-02
"""

from alembic import op

revision = "req_0005"
down_revision = "req_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE requisitions ADD COLUMN package_id uuid;
        CREATE INDEX ix_requisitions_package ON requisitions (package_id)
          WHERE package_id IS NOT NULL;
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE requisitions DROP COLUMN package_id")
