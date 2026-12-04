"""payables: bank statements and matching payments with the bank (part 2)

Source: journey PDF screen 22 ("Upload bank statement (Excel/CSV with UTR/reference, debit
amount, date); Match payments; Mark matched") and BR-508.

- bank_statements: one uploaded statement file (kept in the documents module).
- bank_statement_lines: the money-out lines of a statement. The bank's data (date, amount,
  reference, narration) never changes; only the match status does. A line matches at most
  one payment and a payment at most one line.
- payables_payments gains its bank-match fields: matched by UTR, by amount and date, by
  hand to a line, or marked matched without a line (with a note).

Revision ID: pay_0002
Revises: pay_0001
Create Date: 2026-12-02
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "pay_0002"
down_revision = "pay_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE bank_statements (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          document_id uuid NOT NULL,
          filename varchar(255) NOT NULL,
          sha256 bytea NOT NULL CHECK (length(sha256) = 32),
          bank_label varchar(120),
          rows_read integer NOT NULL,
          lines_kept integer NOT NULL,
          skipped integer NOT NULL,
          problems jsonb NOT NULL DEFAULT '[]'::jsonb,
          uploaded_by uuid NOT NULL,
          uploaded_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE UNIQUE INDEX uq_bank_statements_document ON bank_statements (org_id, document_id);
        CREATE UNIQUE INDEX uq_bank_statements_file ON bank_statements (org_id, sha256);
        CREATE TRIGGER bank_statements_append_only BEFORE UPDATE OR DELETE ON bank_statements
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();

        CREATE TABLE bank_statement_lines (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          statement_id uuid NOT NULL REFERENCES bank_statements (id),
          line_no integer NOT NULL,
          txn_date date NOT NULL,
          amount_paise bigint NOT NULL CHECK (amount_paise > 0),
          reference varchar(80),
          narration varchar(500),
          status varchar(12) NOT NULL DEFAULT 'unmatched'
            CHECK (status IN ('unmatched', 'matched', 'ignored')),
          payment_id uuid REFERENCES payables_payments (id),
          match_kind varchar(16) CHECK (match_kind IN ('utr', 'amount_date', 'manual')),
          decided_by uuid,
          decided_at timestamptz,
          note varchar(500),
          CONSTRAINT ck_bank_line_match CHECK ((status = 'matched') = (payment_id IS NOT NULL))
        );
        CREATE UNIQUE INDEX uq_bank_lines_payment ON bank_statement_lines (payment_id)
          WHERE payment_id IS NOT NULL;
        CREATE INDEX ix_bank_lines_status ON bank_statement_lines (org_id, status, txn_date);
        CREATE INDEX ix_bank_lines_same ON bank_statement_lines
          (org_id, txn_date, amount_paise, upper(reference));

        CREATE FUNCTION bank_statement_lines_guard() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF (NEW.id, NEW.org_id, NEW.statement_id, NEW.line_no, NEW.txn_date,
              NEW.amount_paise, NEW.reference, NEW.narration)
             IS DISTINCT FROM
             (OLD.id, OLD.org_id, OLD.statement_id, OLD.line_no, OLD.txn_date,
              OLD.amount_paise, OLD.reference, OLD.narration) THEN
            RAISE EXCEPTION 'bank statement lines are kept as the bank sent them';
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER bank_statement_lines_guard BEFORE UPDATE ON bank_statement_lines
          FOR EACH ROW EXECUTE FUNCTION bank_statement_lines_guard();
        CREATE TRIGGER bank_statement_lines_no_delete BEFORE DELETE ON bank_statement_lines
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();

        ALTER TABLE payables_payments
          ADD COLUMN bank_match varchar(12) NOT NULL DEFAULT 'unmatched'
            CHECK (bank_match IN ('unmatched', 'matched')),
          ADD COLUMN bank_match_kind varchar(16)
            CHECK (bank_match_kind IN ('utr', 'amount_date', 'manual', 'marked')),
          ADD COLUMN bank_line_id uuid,
          ADD COLUMN bank_matched_by uuid,
          ADD COLUMN bank_matched_at timestamptz,
          ADD COLUMN bank_match_note varchar(500);
        """
    )
    for table, privileges in (
        ("bank_statements", ["SELECT", "INSERT"]),
        ("bank_statement_lines", ["SELECT", "INSERT", "UPDATE"]),
    ):
        policies = {
            f"{table}_tenant_select": ("SELECT", TENANT),
            f"{table}_tenant_insert": ("INSERT", TENANT),
        }
        if "UPDATE" in privileges:
            policies[f"{table}_tenant_update"] = ("UPDATE", TENANT)
        op.execute(enable_rls(table, policies))
        op.execute(grant_app(table, privileges))
    op.execute("REVOKE ALL ON FUNCTION bank_statement_lines_guard() FROM PUBLIC;")


def downgrade() -> None:
    raise NotImplementedError("restore from backup to go back before pay_0002")
