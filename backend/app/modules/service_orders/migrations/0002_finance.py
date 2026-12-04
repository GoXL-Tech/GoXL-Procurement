"""service_orders: invoice, finance review, payment and retention release (part 2)

Source: the reference prototype (Raise tax invoice -> Finance review with verification
checks and "Return to vendor" -> approvals -> Pay & UTR; retention released after the order
is completed and every bill is paid; the order then closes), BR-502 (a mismatch is held
until corrected or overridden with a comment), BR-506 (payment approvers sign by amount
band, then Accounts releases and records the UTR), ADR-0008 (record, never send money).

Revision ID: so_0002
Revises: so_0001
Create Date: 2026-12-04
"""

from alembic import op

revision = "so_0002"
down_revision = "so_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE ra_bills
          ADD COLUMN invoice_no varchar(40),
          ADD COLUMN invoice_date date,
          ADD COLUMN invoice_taxable_paise bigint CHECK (invoice_taxable_paise > 0),
          ADD COLUMN invoice_gst_paise bigint CHECK (invoice_gst_paise >= 0),
          ADD COLUMN invoiced_by uuid,
          ADD COLUMN invoiced_by_vendor boolean,
          ADD COLUMN invoiced_at timestamptz,
          ADD COLUMN verified_by uuid,
          ADD COLUMN verified_at timestamptz,
          ADD COLUMN verify_note varchar(1000),
          ADD COLUMN checks_failed text[],
          ADD COLUMN ledger_entry_ids uuid[],
          ADD COLUMN finance_request_id uuid,
          ADD COLUMN payment_id uuid,
          ADD COLUMN paid_at timestamptz,
          ADD COLUMN returned_reason varchar(1000);
        CREATE UNIQUE INDEX uq_ra_bills_invoice ON ra_bills (org_id, order_id, upper(invoice_no))
          WHERE invoice_no IS NOT NULL;

        ALTER TABLE service_orders
          ADD COLUMN retention_paise bigint,
          ADD COLUMN retention_request_id uuid,
          ADD COLUMN retention_payment_id uuid,
          ADD COLUMN retention_released_at timestamptz,
          ADD COLUMN closed_at timestamptz;
        """
    )


def downgrade() -> None:
    raise NotImplementedError("restore from backup to go back before so_0002")
