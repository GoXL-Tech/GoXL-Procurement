"""payables: bills sent by Receive Material's site purchases

Screen 19 (Receive Material), tab "Site purchases (up to Rs 50,000)", BR-406: the site
records the challan and the vendor's bill together and "the bill goes straight to Accounts
for payment". Such a bill is an ordinary bill in Bills & Payables (posted to the party
ledger, paid through the payment approval ladder and Pay & UTR); its source says where it
came from.

Revision ID: pay_0006
Revises: pay_0005
Create Date: 2026-12-09
"""

from alembic import op

revision = "pay_0006"
down_revision = "pay_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE payables_bills DROP CONSTRAINT payables_bills_source_check;
        ALTER TABLE payables_bills ADD CONSTRAINT payables_bills_source_check
          CHECK (source IN ('entered', 'imported', 'site'));
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE payables_bills DROP CONSTRAINT payables_bills_source_check;
        ALTER TABLE payables_bills ADD CONSTRAINT payables_bills_source_check
          CHECK (source IN ('entered', 'imported'));
        """
    )
