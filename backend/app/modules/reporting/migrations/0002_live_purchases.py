"""reporting: purchase orders made in the suite, counted beside the imported history

A copy of each purchase order line is written when the order is issued
(`purchase_orders.po_issued`), so the analysis and forecast never read another module's
tables. A cancelled order is taken out by recording its cancellation, never by deleting.

Revision ID: rep_0002
Revises: rep_0001
Create Date: 2026-12-08
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "rep_0002"
down_revision = "rep_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE reporting_live_purchases (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          po_id uuid NOT NULL,
          po_number varchar(60) NOT NULL,
          line_ref integer NOT NULL,
          purchase_date date NOT NULL,
          category varchar(100) NOT NULL,
          description varchar(300) NOT NULL,
          uom varchar(16) NOT NULL,
          qty numeric(18, 3) NOT NULL CHECK (qty > 0),
          rate_paise bigint NOT NULL CHECK (rate_paise > 0),
          amount_paise bigint NOT NULL CHECK (amount_paise > 0),
          vendor_name varchar(200),
          project_code varchar(60),
          recorded_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_reporting_live_line UNIQUE (org_id, po_id, line_ref)
        );
        CREATE INDEX ix_reporting_live_date ON reporting_live_purchases (org_id, purchase_date);
        CREATE TRIGGER reporting_live_purchases_append_only
          BEFORE UPDATE OR DELETE ON reporting_live_purchases
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();

        CREATE TABLE reporting_live_cancellations (
          org_id uuid NOT NULL REFERENCES organisations (id),
          po_id uuid NOT NULL,
          reason varchar(500),
          cancelled_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (org_id, po_id)
        );
        CREATE TRIGGER reporting_live_cancellations_append_only
          BEFORE UPDATE OR DELETE ON reporting_live_cancellations
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();
        """
    )
    for table in ("reporting_live_purchases", "reporting_live_cancellations"):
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
    op.execute("DROP TABLE reporting_live_cancellations, reporting_live_purchases")
