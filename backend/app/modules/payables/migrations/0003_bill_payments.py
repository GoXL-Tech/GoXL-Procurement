"""payables: payments of bills and of retention (from service orders, later purchase bills)

A payment against a bill, or the release of retention, is approved by the module that owns
the bill (its finance approval) and recorded here when Accounts pays it, with its ledger
line. `source_type` / `source_id` say which bill or order it pays.

Revision ID: pay_0003
Revises: pay_0002
Create Date: 2026-12-04
"""

from alembic import op

revision = "pay_0003"
down_revision = "pay_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE payables_payments
          DROP CONSTRAINT payables_payments_kind_check,
          ADD CONSTRAINT payables_payments_kind_check
            CHECK (kind IN ('on_account', 'against_bills', 'retention')),
          ADD COLUMN source_module varchar(64),
          ADD COLUMN source_type varchar(32),
          ADD COLUMN source_id uuid;
        CREATE UNIQUE INDEX uq_payables_payments_source
          ON payables_payments (org_id, source_module, source_type, source_id)
          WHERE source_id IS NOT NULL AND status = 'released';
        """
    )


def downgrade() -> None:
    raise NotImplementedError("restore from backup to go back before pay_0003")
