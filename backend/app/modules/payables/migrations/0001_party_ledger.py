"""payables: party ledger and payments (part 1)

Sources: journey PDF screen 22 (JM p.32-33), BR-506..510, ADR-0008 (record payments, never
initiate them).

- ledger_entries: one line per money event with one vendor, append-only. credit = the
  company owes the vendor more (opening dues, later bills); debit = the company paid or
  advanced. Balance payable = credits - debits; a negative balance is an advance.
  A mistake is corrected only by a reversing entry (`reverses_entry_id`), never edited.
- payables_payments: a payment from request to release. On-account / advance payments go
  through the payment approval ladder; Accounts releases an approved payment, which writes
  the ledger debit. A UTR may be added later; one UTR is used once per company.
- payables_vendor_statement(): the vendor's own lines with one company (vendor context),
  without internal notes or projects.
- Forced RLS on org_id: a company sees only its own ledger.

Revision ID: pay_0001
Revises:
Create Date: 2026-12-01
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "pay_0001"
down_revision = None
branch_labels = ("payables",)
depends_on = ("org_0001", "core_0001")

ENTRY_TYPES = (
    "('opening_balance', 'payment', 'advance_payment', 'reversal', 'bill', 'tds',"
    " 'retention_held', 'retention_released', 'debit_note', 'credit_note')"
)
PAY_STATUS = "('awaiting_approval', 'approved', 'rejected', 'released', 'cancelled', 'reversed')"
MODES = "('neft', 'rtgs', 'imps', 'upi', 'cheque', 'demand_draft')"
KIND = "coalesce(current_setting('app.org_kind', true), '')"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE ledger_entries (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          vendor_org_id uuid NOT NULL REFERENCES organisations (id),
          entry_date date NOT NULL,
          entry_type varchar(24) NOT NULL CHECK (entry_type IN {ENTRY_TYPES}),
          debit_paise bigint NOT NULL DEFAULT 0 CHECK (debit_paise >= 0),
          credit_paise bigint NOT NULL DEFAULT 0 CHECK (credit_paise >= 0),
          reference varchar(64),
          particulars varchar(300) NOT NULL,
          note varchar(500),
          project_id uuid,
          source_type varchar(32),
          source_id uuid,
          reverses_entry_id uuid REFERENCES ledger_entries (id),
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_ledger_one_side CHECK ((debit_paise > 0) <> (credit_paise > 0))
        );
        CREATE INDEX ix_ledger_party ON ledger_entries (org_id, vendor_org_id, entry_date, created_at);
        -- One opening balance line per vendor (a correction reverses it and adds a new one
        -- only after the reversal: enforced in the service).
        CREATE UNIQUE INDEX uq_ledger_reversed_once ON ledger_entries (reverses_entry_id)
          WHERE reverses_entry_id IS NOT NULL;
        CREATE TRIGGER ledger_entries_append_only BEFORE UPDATE OR DELETE ON ledger_entries
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();

        CREATE TABLE payables_payments (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          vendor_org_id uuid NOT NULL REFERENCES organisations (id),
          kind varchar(16) NOT NULL CHECK (kind IN ('on_account', 'against_bills')),
          amount_paise bigint NOT NULL CHECK (amount_paise > 0),
          project_id uuid,
          purpose varchar(300),
          status varchar(20) NOT NULL DEFAULT 'awaiting_approval'
            CHECK (status IN {PAY_STATUS}),
          approval_request_id uuid,
          paid_on date,
          mode varchar(16) CHECK (mode IN {MODES}),
          bank_account_id uuid,
          bank_name varchar(120),
          ifsc varchar(11),
          account_last4 varchar(4),
          utr varchar(40),
          ledger_entry_id uuid REFERENCES ledger_entries (id),
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          released_by uuid,
          released_at timestamptz,
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_payment_released CHECK (
            status NOT IN ('released', 'reversed')
            OR (paid_on IS NOT NULL AND mode IS NOT NULL AND ledger_entry_id IS NOT NULL))
        );
        CREATE UNIQUE INDEX uq_payables_payments_utr ON payables_payments (org_id, upper(utr))
          WHERE utr IS NOT NULL;
        CREATE INDEX ix_payables_payments_status ON payables_payments (org_id, status);

        -- The vendor's own statement with one company (vendor context only). No internal
        -- notes, projects or users.
        CREATE FUNCTION payables_vendor_statement(p_buyer uuid)
        RETURNS TABLE (entry_date date, entry_type text, reference text, particulars text,
                       debit_paise bigint, credit_paise bigint, created_at timestamptz)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF {KIND} <> 'vendor' OR app_current_org() IS NULL THEN
            RAISE EXCEPTION 'vendor statements are for vendors only';
          END IF;
          RETURN QUERY
            SELECT e.entry_date, e.entry_type::text, e.reference::text, e.particulars::text,
                   e.debit_paise, e.credit_paise, e.created_at
            FROM ledger_entries e
            WHERE e.org_id = p_buyer AND e.vendor_org_id = app_current_org()
            ORDER BY e.entry_date, e.created_at;
        END $$;
        REVOKE ALL ON FUNCTION payables_vendor_statement(uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION payables_vendor_statement(uuid) TO goxl_app;
        """
    )
    op.execute(
        enable_rls(
            "ledger_entries",
            {
                "ledger_entries_tenant_select": ("SELECT", TENANT),
                "ledger_entries_tenant_insert": ("INSERT", TENANT),
            },
        )
    )
    op.execute(grant_app("ledger_entries", ["SELECT", "INSERT"]))
    op.execute(
        enable_rls(
            "payables_payments",
            {
                "payables_payments_tenant_select": ("SELECT", TENANT),
                "payables_payments_tenant_insert": ("INSERT", TENANT),
                "payables_payments_tenant_update": ("UPDATE", TENANT),
            },
        )
    )
    op.execute(grant_app("payables_payments", ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    raise NotImplementedError("restore from backup to go back before pay_0001")
