"""rfq: an RFQ for a bulk contract

An RFQ asks either for what one approved requisition needs, or for a bulk rate over several
sites (Bulk Orders & Site Call-offs), which no single requisition covers. The second kind
keeps the contract it asks for in `bulk_spec`. Exactly one of the two is there.

Revision ID: rfq_0003
Revises: rfq_0002
Create Date: 2026-12-30
"""

from alembic import op

revision = "rfq_0003"
down_revision = "rfq_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE rfqs
          ALTER COLUMN requisition_id DROP NOT NULL,
          ADD COLUMN bulk_spec jsonb,
          ADD CONSTRAINT ck_rfqs_source CHECK ((requisition_id IS NULL) <> (bulk_spec IS NULL));
        """
    )


def downgrade() -> None:
    # Bulk RFQs cannot exist without this column; with any present this refuses, on purpose.
    op.execute(
        """
        ALTER TABLE rfqs
          DROP CONSTRAINT ck_rfqs_source,
          DROP COLUMN bulk_spec,
          ALTER COLUMN requisition_id SET NOT NULL;
        """
    )
