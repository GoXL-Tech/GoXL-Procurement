"""Payables 0009: which of the company's own bank accounts a payment left from.

A name only, as Accounts writes it ("HDFC current 4471"); a matched bank statement gives it
when nobody typed it.
"""

from __future__ import annotations

from alembic import op

revision = "pay_0009"
down_revision = "pay_0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE payables_payments ADD COLUMN paid_from varchar(80)")


def downgrade() -> None:
    op.execute("ALTER TABLE payables_payments DROP COLUMN paid_from")
