"""receiving: service GRN, site purchases and their confirmation (part 2)

Prototype screen "Receive Material" (screen 19), tabs "Service GRN" and "Site purchases
(up to Rs 50,000)", and the in-charge's confirmation of both.

- receiving_service_grns / _lines: the work executed and accepted at site against a service
  order, per order line, with the measurement reference, work area and the contractor's
  representative.
- receiving_site_purchases: a small purchase bought at site without a PO, from a vendor the
  company has approved: challan and bill together, total (with GST) at most Rs 50,000
  (BR-406). The bill itself is kept by Bills & Payables; its id is noted here.
- receiving_receipt_confirmations: the engineering in-charge's confirmation of a service GRN
  or a site purchase (material GRNs keep receiving_confirmations).
- receiving_attachments: files kept with a receipt (measurement sheets, photos, challan,
  vendor invoice), stored by the documents module.

All append-only, as in part 1.

Revision ID: rcv_0002
Revises: rcv_0001
Create Date: 2026-12-09
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "rcv_0002"
down_revision = "rcv_0001"
branch_labels = None
depends_on = None

TABLES = (
    "receiving_service_grns",
    "receiving_service_grn_lines",
    "receiving_site_purchases",
    "receiving_receipt_confirmations",
    "receiving_attachments",
)


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE receiving_service_grns (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          number varchar(30) NOT NULL,
          order_id uuid NOT NULL,
          order_no varchar(20) NOT NULL,
          vendor_org_id uuid NOT NULL,
          project_id uuid,
          received_on date NOT NULL,
          measurement_ref varchar(100),
          work_area varchar(200),
          contractor_rep varchar(120),
          remarks varchar(1000),
          recorded_by uuid NOT NULL,
          recorded_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_receiving_service_grn_number UNIQUE (org_id, number)
        );
        CREATE INDEX ix_receiving_service_grns_order ON receiving_service_grns (org_id, order_id);

        CREATE TABLE receiving_service_grn_lines (
          grn_id uuid NOT NULL REFERENCES receiving_service_grns (id),
          org_id uuid NOT NULL REFERENCES organisations (id),
          order_line_id uuid NOT NULL,
          line_no smallint NOT NULL,
          service_code varchar(40) NOT NULL,
          title varchar(200) NOT NULL,
          unit varchar(16) NOT NULL,
          qty numeric(14, 3) NOT NULL CHECK (qty > 0),
          PRIMARY KEY (grn_id, order_line_id)
        );

        CREATE TABLE receiving_site_purchases (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          number varchar(30) NOT NULL,
          project_id uuid NOT NULL,
          store_id uuid NOT NULL,
          department varchar(80),
          vendor_org_id uuid NOT NULL,
          challan_no varchar(60) NOT NULL CHECK (btrim(challan_no) <> ''),
          challan_date date NOT NULL,
          description varchar(300) NOT NULL,
          material_item_id uuid,
          item_code varchar(40),
          qty numeric(18, 3) NOT NULL CHECK (qty > 0),
          uom varchar(16) NOT NULL,
          taxable_paise bigint NOT NULL CHECK (taxable_paise > 0),
          gst_bp integer NOT NULL CHECK (gst_bp IN (0, 500, 1200, 1800, 2800)),
          total_paise bigint NOT NULL CHECK (total_paise > 0 AND total_paise <= 5000000),
          bill_no varchar(40) NOT NULL,
          bill_date date NOT NULL,
          bill_awaited boolean NOT NULL,
          bill_id uuid NOT NULL,
          recorded_by uuid NOT NULL,
          recorded_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_receiving_site_purchase_number UNIQUE (org_id, number)
        );
        CREATE UNIQUE INDEX uq_receiving_site_purchase_challan
          ON receiving_site_purchases (org_id, vendor_org_id, lower(btrim(challan_no)));

        CREATE TABLE receiving_receipt_confirmations (
          kind varchar(20) NOT NULL CHECK (kind IN ('service_grn', 'site_purchase')),
          subject_id uuid NOT NULL,
          org_id uuid NOT NULL REFERENCES organisations (id),
          confirmed_by uuid NOT NULL,
          remarks varchar(500),
          confirmed_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (kind, subject_id)
        );

        CREATE TABLE receiving_attachments (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          subject_kind varchar(20) NOT NULL
            CHECK (subject_kind IN ('service_grn', 'site_purchase')),
          subject_id uuid NOT NULL,
          role varchar(20) NOT NULL CHECK (role IN ('measurement', 'challan', 'invoice')),
          document_id uuid NOT NULL,
          filename varchar(200) NOT NULL
        );
        CREATE INDEX ix_receiving_attachments_subject
          ON receiving_attachments (org_id, subject_kind, subject_id);
        """
    )
    for table in TABLES:
        op.execute(
            f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table}"
            " FOR EACH ROW EXECUTE FUNCTION app_forbid_change()"
        )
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
    op.execute("DROP TABLE " + ", ".join(reversed(TABLES)))
