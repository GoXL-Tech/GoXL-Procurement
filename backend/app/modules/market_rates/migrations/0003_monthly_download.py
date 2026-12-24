"""market_rates: the monthly download loads the official file by itself

A file loaded by the scheduled download has no person behind it: `imported_by` may be
empty, and `fetched_from` keeps the address it was downloaded from. A file a Platform
Administrator uploads still records who did it.

Revision ID: mkt_0003
Revises: mkt_0002
Create Date: 2026-12-24
"""

from alembic import op

revision = "mkt_0003"
down_revision = "mkt_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE market_rate_imports ALTER COLUMN imported_by DROP NOT NULL;
        ALTER TABLE market_rate_imports ADD COLUMN fetched_from text;
        ALTER TABLE market_rate_imports ADD CONSTRAINT market_rate_imports_who
          CHECK (imported_by IS NOT NULL OR fetched_from IS NOT NULL);
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE market_rate_imports DROP CONSTRAINT market_rate_imports_who;
        ALTER TABLE market_rate_imports DROP COLUMN fetched_from;
        ALTER TABLE market_rate_imports ALTER COLUMN imported_by SET NOT NULL;
        """
    )
