"""workflow: what an approver has to know before saying yes

The module that asks for an approval may say what is unusual about it: an award above the
project's limit, or against one of the company's own rules, with the reason given.

Revision ID: wf_0004
Revises: wf_0003
Create Date: 2027-01-02
"""

from alembic import op

revision = "wf_0004"
down_revision = "wf_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE approval_requests ADD COLUMN warning varchar(2000);")


def downgrade() -> None:
    op.execute("ALTER TABLE approval_requests DROP COLUMN warning;")
