"""receiving: material challans, goods receipts (GRN) and the in-charge's confirmation

Prototype screen "Receive Material" (screen 19). A challan is the vendor's delivery note
for one purchase order line; a GRN records what was received, rejected and accepted against
one challan; the engineering in-charge confirms it. Everything is append-only: a receipt is
a fact, never edited or deleted.

Revision ID: rcv_0001
Revises:
Create Date: 2026-12-09
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "rcv_0001"
down_revision = None
branch_labels = ("receiving",)
depends_on = ("org_0001", "core_0001")

TABLES = ("receiving_challans", "receiving_grns", "receiving_confirmations")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE receiving_challans (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          po_id uuid NOT NULL,
          po_number varchar(60) NOT NULL,
          line_ref integer NOT NULL,
          project_id uuid NOT NULL,
          store_id uuid NOT NULL,
          challan_no varchar(60) NOT NULL CHECK (btrim(challan_no) <> ''),
          challan_date date NOT NULL,
          qty numeric(18, 3) NOT NULL CHECK (qty > 0),
          vehicle_no varchar(30),
          lr_no varchar(60),
          remarks varchar(500),
          document_id uuid,
          recorded_by uuid NOT NULL,
          recorded_at timestamptz NOT NULL DEFAULT now()
        );
        -- BR-403: a challan number already recorded for the same PO is refused.
        CREATE UNIQUE INDEX uq_receiving_challan_no
          ON receiving_challans (org_id, po_id, lower(btrim(challan_no)));
        CREATE INDEX ix_receiving_challans_po ON receiving_challans (org_id, po_id);
        CREATE TRIGGER receiving_challans_append_only
          BEFORE UPDATE OR DELETE ON receiving_challans
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();

        CREATE TABLE receiving_grns (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          number varchar(30) NOT NULL,
          challan_id uuid NOT NULL REFERENCES receiving_challans (id),
          po_id uuid NOT NULL,
          line_ref integer NOT NULL,
          project_id uuid NOT NULL,
          store_id uuid NOT NULL,
          item_code varchar(40),
          qty_received numeric(18, 3) NOT NULL CHECK (qty_received > 0),
          qty_rejected numeric(18, 3) NOT NULL CHECK (qty_rejected >= 0),
          qty_accepted numeric(18, 3) NOT NULL CHECK (qty_accepted >= 0),
          quality varchar(30) NOT NULL
            CHECK (quality IN ('passed', 'passed_with_remarks', 'rejected')),
          received_on date NOT NULL,
          remarks varchar(1000),
          recorded_by uuid NOT NULL,
          recorded_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_receiving_grn_challan UNIQUE (challan_id),
          CONSTRAINT uq_receiving_grn_number UNIQUE (org_id, number),
          CHECK (qty_rejected <= qty_received),
          CHECK (qty_accepted = qty_received - qty_rejected)
        );
        CREATE INDEX ix_receiving_grns_po ON receiving_grns (org_id, po_id);
        CREATE TRIGGER receiving_grns_append_only
          BEFORE UPDATE OR DELETE ON receiving_grns
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();

        CREATE TABLE receiving_confirmations (
          grn_id uuid PRIMARY KEY REFERENCES receiving_grns (id),
          org_id uuid NOT NULL REFERENCES organisations (id),
          confirmed_by uuid NOT NULL,
          remarks varchar(500),
          confirmed_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE TRIGGER receiving_confirmations_append_only
          BEFORE UPDATE OR DELETE ON receiving_confirmations
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();
        """
    )
    for table in TABLES:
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
    op.execute("DROP TABLE receiving_confirmations, receiving_grns, receiving_challans")
