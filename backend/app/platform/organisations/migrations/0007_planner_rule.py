"""organisations: the company's own release-RFQ-by rule (BRG-C3)

The procurement planner works out when an RFQ must go out so that material reaches site
in time: the need-by date, less the lead time, less whatever head-start this company
wants. **The founder's answer of 11 Dec 2026 is that the company's own Super Admin sets
that head-start** - it is a rule of the institution, not a figure the product fixes.

Both columns are null until somebody sets them, and null is not zero:

- `rfq_buffer_days` null means the planner shows the plain subtraction, need-by less lead
  time, and says so. A company that sets 7 is saying "a week in hand before that".
- `plan_due_soon_days` null means a row is overdue or it is not; there is no "due soon"
  bucket until the company says how near is near.

Revision ID: org_0007
Revises: org_0006
Create Date: 2026-12-29
"""

from alembic import op

revision = "org_0007"
down_revision = "org_0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE organisation_settings
          ADD COLUMN rfq_buffer_days integer
            CONSTRAINT ck_org_rfq_buffer CHECK (rfq_buffer_days BETWEEN 0 AND 365),
          ADD COLUMN plan_due_soon_days integer
            CONSTRAINT ck_org_due_soon CHECK (plan_due_soon_days BETWEEN 1 AND 365);
        """
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE organisation_settings"
        " DROP COLUMN plan_due_soon_days, DROP COLUMN rfq_buffer_days;"
    )
