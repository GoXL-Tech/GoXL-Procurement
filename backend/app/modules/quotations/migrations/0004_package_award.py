"""quotations: several awards sent for approval as one

Orders are made one for each award, each known by its own `approval_id`. Awards approved
together carry the approval they really wait for in `package_approval_id`.

Revision ID: quo_0004
Revises: quo_0003
Create Date: 2027-01-02
"""

from alembic import op

revision = "quo_0004"
down_revision = "quo_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE quotation_awards ADD COLUMN package_approval_id uuid;
        CREATE INDEX ix_awards_package_approval ON quotation_awards (package_approval_id)
          WHERE package_approval_id IS NOT NULL;
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE quotation_awards DROP COLUMN package_approval_id")
