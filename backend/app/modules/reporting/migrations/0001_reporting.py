"""reporting: previous years' purchase data (Past Data & Forecast, prototype "Import data")

An import is a batch: the file is kept (documents), its lines are append-only, and a wrong
import is taken out by recording a removal with a reason, never by deleting history.

Revision ID: rep_0001
Revises:
Create Date: 2026-12-05
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "rep_0001"
down_revision = None
branch_labels = ("reporting",)
depends_on = ("org_0001", "core_0001")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE reporting_import_batches (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          document_id uuid,
          sha256 bytea NOT NULL CHECK (length(sha256) = 32),
          filename varchar(255) NOT NULL,
          lines integer NOT NULL CHECK (lines > 0),
          skipped jsonb NOT NULL DEFAULT '[]'::jsonb,
          imported_by uuid NOT NULL,
          imported_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_reporting_import_file UNIQUE (org_id, sha256)
        );
        CREATE TRIGGER reporting_import_batches_append_only
          BEFORE UPDATE OR DELETE ON reporting_import_batches
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();

        CREATE TABLE reporting_import_removals (
          batch_id uuid PRIMARY KEY REFERENCES reporting_import_batches (id),
          org_id uuid NOT NULL REFERENCES organisations (id),
          reason varchar(500) NOT NULL CHECK (btrim(reason) <> ''),
          removed_by uuid NOT NULL,
          removed_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE TRIGGER reporting_import_removals_append_only
          BEFORE UPDATE OR DELETE ON reporting_import_removals
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();

        CREATE TABLE reporting_purchase_history (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          batch_id uuid NOT NULL REFERENCES reporting_import_batches (id),
          line_no integer NOT NULL,
          purchase_date date NOT NULL,
          category varchar(100) NOT NULL,
          category_guessed boolean NOT NULL DEFAULT false,
          description varchar(300) NOT NULL,
          uom varchar(16) NOT NULL,
          qty numeric(18, 3) NOT NULL CHECK (qty > 0),
          rate_paise bigint NOT NULL CHECK (rate_paise > 0),
          amount_paise bigint NOT NULL CHECK (amount_paise > 0),
          vendor_name varchar(200),
          project_code varchar(60)
        );
        CREATE INDEX ix_reporting_history_date ON reporting_purchase_history (org_id, purchase_date);
        CREATE INDEX ix_reporting_history_category
          ON reporting_purchase_history (org_id, category);
        CREATE TRIGGER reporting_purchase_history_append_only
          BEFORE UPDATE OR DELETE ON reporting_purchase_history
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();
        """
    )
    for table in (
        "reporting_import_batches",
        "reporting_import_removals",
        "reporting_purchase_history",
    ):
        op.execute(
            enable_rls(
                table,
                {
                    f"{table}_tenant_select": ("SELECT", TENANT),
                    f"{table}_tenant_insert": ("INSERT", TENANT),
                },
            )
        )
        op.execute(grant_app(table, ["SELECT", "INSERT"]))


def downgrade() -> None:
    op.execute(
        "DROP TABLE reporting_purchase_history, reporting_import_removals, reporting_import_batches"
    )
