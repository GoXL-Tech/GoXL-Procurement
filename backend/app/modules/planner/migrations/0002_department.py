"""planner: the department a planned material is for

The CEO Summary counts what is overdue to procure per department. A plan row had only its
project, so a person may now say which of the project's departments asked for it.

Revision ID: pln_0002
Revises: pln_0001
Create Date: 2027-01-02
"""

from alembic import op

revision = "pln_0002"
down_revision = "pln_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE procurement_plan_items ADD COLUMN department_id uuid")


def downgrade() -> None:
    op.execute("ALTER TABLE procurement_plan_items DROP COLUMN department_id")
