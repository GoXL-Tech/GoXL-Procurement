"""invoices: vendor purchase invoices against purchase orders and the three-way match

Prototype screen "POs, Delivery & Invoices", tab "Invoices & 3-way match". The vendor
submits its tax invoice against a purchase order from the portal (or Accounts records it on
the vendor's behalf); Accounts runs the three-way match (PO vs GRN vs invoice, BR-501); a
mismatch holds it until corrected or overridden with a comment (BR-502); the same invoice
number twice from one vendor is refused (BR-503); a verified invoice goes to the payment
approval ladder (BR-506) and Accounts records the payment with its UTR (BR-507).

Revision ID: pinv_0001
Revises:
Create Date: 2026-12-09
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "pinv_0001"
down_revision = None
branch_labels = ("invoices",)
depends_on = ("org_0001", "core_0001")

STATUSES = "'submitted', 'mismatch', 'verified', 'approved', 'paid', 'returned'"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE purchase_invoices (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          po_id uuid NOT NULL,
          po_number varchar(60) NOT NULL,
          vendor_org_id uuid NOT NULL,
          project_id uuid NOT NULL,
          invoice_no varchar(40) NOT NULL CHECK (btrim(invoice_no) <> ''),
          invoice_date date NOT NULL,
          basic_paise bigint NOT NULL CHECK (basic_paise > 0),
          freight_paise bigint NOT NULL DEFAULT 0 CHECK (freight_paise >= 0),
          gst_paise bigint NOT NULL CHECK (gst_paise >= 0),
          total_paise bigint NOT NULL CHECK (total_paise > 0),
          due_date date NOT NULL,
          status varchar(12) NOT NULL DEFAULT 'submitted' CHECK (status IN ({STATUSES})),
          by_vendor boolean NOT NULL,
          submitted_by uuid NOT NULL,
          submitted_at timestamptz NOT NULL DEFAULT now(),
          document_id uuid,
          match_issues text[],
          checked_by uuid,
          checked_at timestamptz,
          override_note varchar(1000),
          verified_by uuid,
          verified_at timestamptz,
          ledger_entry_ids uuid[],
          payment_request_id uuid,
          approved_at timestamptz,
          payment_id uuid,
          paid_at timestamptz,
          returned_reason varchar(1000),
          returned_at timestamptz,
          updated_at timestamptz NOT NULL DEFAULT now(),
          CHECK (total_paise = basic_paise + freight_paise + gst_paise),
          CHECK (status <> 'returned' OR returned_reason IS NOT NULL),
          CHECK (status <> 'paid' OR payment_id IS NOT NULL)
        );
        -- BR-503: one vendor's invoice number is used once (a returned invoice frees it).
        CREATE UNIQUE INDEX uq_purchase_invoice_no
          ON purchase_invoices (org_id, vendor_org_id, upper(btrim(invoice_no)))
          WHERE status <> 'returned';
        CREATE INDEX ix_purchase_invoices_po ON purchase_invoices (org_id, po_id);
        CREATE INDEX ix_purchase_invoices_status ON purchase_invoices (org_id, status);

        CREATE TABLE purchase_invoice_lines (
          invoice_id uuid NOT NULL REFERENCES purchase_invoices (id),
          org_id uuid NOT NULL REFERENCES organisations (id),
          line_ref integer NOT NULL,
          description varchar(300) NOT NULL,
          uom varchar(20),
          qty numeric(18, 3) NOT NULL CHECK (qty > 0),
          rate_paise bigint NOT NULL CHECK (rate_paise > 0),
          gst_bp integer NOT NULL CHECK (gst_bp BETWEEN 0 AND 10000),
          basic_paise bigint NOT NULL CHECK (basic_paise > 0),
          gst_paise bigint NOT NULL CHECK (gst_paise >= 0),
          PRIMARY KEY (invoice_id, line_ref)
        );
        CREATE TRIGGER purchase_invoice_lines_append_only
          BEFORE UPDATE OR DELETE ON purchase_invoice_lines
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();
        """
    )
    op.execute(
        enable_rls(
            "purchase_invoices",
            {
                "purchase_invoices_tenant_select": ("SELECT", TENANT),
                "purchase_invoices_tenant_insert": ("INSERT", TENANT),
                "purchase_invoices_tenant_update": ("UPDATE", TENANT),
            },
        )
    )
    op.execute(grant_app("purchase_invoices", ["SELECT", "INSERT", "UPDATE"]))
    op.execute(
        enable_rls(
            "purchase_invoice_lines",
            {
                "purchase_invoice_lines_tenant_select": ("SELECT", TENANT),
                "purchase_invoice_lines_tenant_insert": ("INSERT", TENANT),
            },
        )
    )
    op.execute(grant_app("purchase_invoice_lines", ["SELECT", "INSERT"]))

    # The vendor's own invoices across the companies it supplies. A vendor is a different
    # tenant from the company that owns the rows, so row-level security cannot serve this
    # read: the function narrows on `app_current_org()` itself and refuses non-vendors.
    op.execute(
        """
        CREATE FUNCTION purchase_invoices_for_vendor()
        RETURNS TABLE (id uuid, company_org_id uuid, po_id uuid, po_number text,
                       invoice_no text, invoice_date date, basic_paise bigint,
                       freight_paise bigint, gst_paise bigint, total_paise bigint,
                       due_date date, status text, submitted_at timestamptz,
                       returned_reason text, paid_at timestamptz)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF current_setting('app.org_kind', true) IS DISTINCT FROM 'vendor'
             OR app_current_org() IS NULL THEN
            RAISE EXCEPTION 'for vendors only';
          END IF;
          RETURN QUERY
            SELECT i.id, i.org_id, i.po_id, i.po_number::text, i.invoice_no::text,
                   i.invoice_date, i.basic_paise, i.freight_paise, i.gst_paise,
                   i.total_paise, i.due_date, i.status::text, i.submitted_at,
                   i.returned_reason::text, i.paid_at
            FROM purchase_invoices i
            WHERE i.vendor_org_id = app_current_org()
            ORDER BY i.submitted_at DESC;
        END $$;
        REVOKE ALL ON FUNCTION purchase_invoices_for_vendor() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION purchase_invoices_for_vendor() TO goxl_app;
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION purchase_invoices_for_vendor()")
    op.execute("DROP TABLE purchase_invoice_lines, purchase_invoices")
