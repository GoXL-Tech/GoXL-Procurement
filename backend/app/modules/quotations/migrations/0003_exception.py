"""quotations: why an award above the limit or against a rule was sent all the same

Revision ID: quo_0003
Revises: quo_0002
Create Date: 2027-01-02
"""

from alembic import op

revision = "quo_0003"
down_revision = "quo_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE quotation_awards ADD COLUMN exception varchar(3000);")


def downgrade() -> None:
    op.execute("ALTER TABLE quotation_awards DROP COLUMN exception;")
