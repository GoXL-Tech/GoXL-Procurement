"""payables: bills entered or imported directly - legacy invoices (Bills & Payables)

Sources: journey PDF screen 21 (every pending bill, "covering legacy invoices and those
raised in the suite"), the reference prototype's legacy bills (invoice number, vendor,
project, description, HSN, amount, invoice date, due date; posted to the vendor's ledger),
BR-506 (payment approvers sign by amount band, then Accounts pays and records the UTR).

A bill posts its amount to the Party Ledger as owed when entered; it is paid through the
payment approval ladder. A wrong bill is cancelled (its ledger line reversed), never edited.

Revision ID: pay_0004
Revises: pay_0003
Create Date: 2026-12-04
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "pay_0004"
down_revision = "pay_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE payables_bills (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          vendor_org_id uuid NOT NULL REFERENCES organisations (id),
          invoice_no varchar(40) NOT NULL,
          invoice_date date NOT NULL,
          due_date date NOT NULL,
          amount_paise bigint NOT NULL CHECK (amount_paise > 0),
          description varchar(300) NOT NULL,
          hsn_sac varchar(8),
          project_id uuid,
          source varchar(8) NOT NULL CHECK (source IN ('entered', 'imported')),
          note varchar(500),
          status varchar(20) NOT NULL DEFAULT 'pending' CHECK (status IN
            ('pending', 'awaiting_approval', 'approved', 'paid', 'cancelled')),
          ledger_entry_id uuid REFERENCES ledger_entries (id),
          approval_request_id uuid,
          payment_id uuid REFERENCES payables_payments (id),
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_payables_bills_due CHECK (due_date >= invoice_date)
        );
        CREATE UNIQUE INDEX uq_payables_bills_invoice
          ON payables_bills (org_id, vendor_org_id, upper(invoice_no)) WHERE status <> 'cancelled';
        CREATE INDEX ix_payables_bills_due ON payables_bills (org_id, status, due_date);
        """
    )
    op.execute(
        enable_rls(
            "payables_bills",
            {
                "payables_bills_tenant_select": ("SELECT", TENANT),
                "payables_bills_tenant_insert": ("INSERT", TENANT),
                "payables_bills_tenant_update": ("UPDATE", TENANT),
            },
        )
    )
    op.execute(grant_app("payables_bills", ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    raise NotImplementedError("restore from backup to go back before pay_0004")
