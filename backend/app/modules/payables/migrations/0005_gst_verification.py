"""payables: GST Verification (screen 20), part 1

Sources: screen-specifications.md §20 (GSTR-2B reconciliation, statuses, counts, tabs,
actions), the reference prototype (GSTR-2B columns: supplier GSTIN, invoice number, taxable
value, integrated / central / state tax; match on supplier GSTIN + invoice number, tax within
Rs 1; GSTR-1 due on the 11th of the next month; the hold counts only while the company's
"GST hold" rule is on), six-stage-journey.md (a mismatch holds payment), BR-504 (payment
approval is blocked while an invoice is on GST hold), BR-505 (manual reconciliation with
an audit trail).

- gstr2b_uploads / gstr2b_lines: each uploaded GSTR-2B and its lines, kept as uploaded.
- gst_invoice_checks: per invoice (identified by the module that owns it), the latest
  reconciliation result, the hold and any manual reconciliation.
- payables_bills.gst_rate_bp: the GST rate inside a legacy bill's amount (prototype: 18%).

Revision ID: pay_0005
Revises: pay_0004
Create Date: 2026-12-05
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "pay_0005"
down_revision = "pay_0004"
branch_labels = None
depends_on = None

STATUSES = (
    "('matched', 'value_mismatch', 'not_in_gstr2b', 'awaiting_gstr1', 'gstin_cancelled',"
    " 'gstin_suspended', 'not_checked', 'reconciled_manual')"
)


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE payables_bills
          ADD COLUMN gst_rate_bp integer NOT NULL DEFAULT 1800
            CHECK (gst_rate_bp BETWEEN 0 AND 2800);

        CREATE TABLE gstr2b_uploads (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          document_id uuid NOT NULL,
          sha256 bytea NOT NULL CHECK (length(sha256) = 32),
          filename varchar(255) NOT NULL,
          period varchar(7),
          lines integer NOT NULL,
          problems jsonb NOT NULL DEFAULT '[]'::jsonb,
          uploaded_by uuid NOT NULL,
          uploaded_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_gstr2b_file UNIQUE (org_id, sha256)
        );
        CREATE TRIGGER gstr2b_uploads_append_only BEFORE UPDATE OR DELETE ON gstr2b_uploads
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();

        CREATE TABLE gstr2b_lines (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          upload_id uuid NOT NULL REFERENCES gstr2b_uploads (id),
          line_no integer NOT NULL,
          supplier_gstin varchar(15) NOT NULL,
          invoice_no varchar(40) NOT NULL,
          invoice_date date,
          taxable_paise bigint NOT NULL CHECK (taxable_paise >= 0),
          tax_paise bigint NOT NULL CHECK (tax_paise >= 0)
        );
        CREATE INDEX ix_gstr2b_lines_match
          ON gstr2b_lines (org_id, supplier_gstin, upper(invoice_no));
        CREATE TRIGGER gstr2b_lines_append_only BEFORE UPDATE OR DELETE ON gstr2b_lines
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();

        CREATE TABLE gst_invoice_checks (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          source_module varchar(64) NOT NULL,
          subject_type varchar(32) NOT NULL,
          subject_id uuid NOT NULL,
          invoice_no varchar(40) NOT NULL,
          status varchar(20) NOT NULL CHECK (status IN {STATUSES}),
          note varchar(500),
          tax_in_gstr2b_paise bigint,
          checked_at timestamptz NOT NULL DEFAULT now(),
          on_hold boolean NOT NULL DEFAULT false,
          hold_reason varchar(500),
          held_by uuid,
          held_at timestamptz,
          manual_note varchar(500),
          manual_by uuid,
          manual_at timestamptz,
          CONSTRAINT uq_gst_invoice_checks UNIQUE (org_id, source_module, subject_type, subject_id)
        );
        """
    )
    for table, privileges in (
        ("gstr2b_uploads", ["SELECT", "INSERT"]),
        ("gstr2b_lines", ["SELECT", "INSERT"]),
        ("gst_invoice_checks", ["SELECT", "INSERT", "UPDATE"]),
    ):
        policies = {
            f"{table}_tenant_select": ("SELECT", TENANT),
            f"{table}_tenant_insert": ("INSERT", TENANT),
        }
        if "UPDATE" in privileges:
            policies[f"{table}_tenant_update"] = ("UPDATE", TENANT)
        op.execute(enable_rls(table, policies))
        op.execute(grant_app(table, privileges))


def downgrade() -> None:
    raise NotImplementedError("restore from backup to go back before pay_0005")
