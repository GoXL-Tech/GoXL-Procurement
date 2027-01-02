"""invoices: the vendor can open the bill file of its own invoice

`purchase_invoices_for_vendor()` also returns the invoice's `document_id`, so the vendor's
portal can ask for a download link to its own bill (the link is still made by this module,
after it checked the invoice is the vendor's).

Revision ID: pinv_0002
Revises: pinv_0001
Create Date: 2027-01-02
"""

from alembic import op

revision = "pinv_0002"
down_revision = "pinv_0001"
branch_labels = None
depends_on = None

OLD = """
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

NEW = """
        CREATE FUNCTION purchase_invoices_for_vendor()
        RETURNS TABLE (id uuid, company_org_id uuid, po_id uuid, po_number text,
                       invoice_no text, invoice_date date, basic_paise bigint,
                       freight_paise bigint, gst_paise bigint, total_paise bigint,
                       due_date date, status text, submitted_at timestamptz,
                       returned_reason text, paid_at timestamptz, document_id uuid)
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
                   i.returned_reason::text, i.paid_at, i.document_id
            FROM purchase_invoices i
            WHERE i.vendor_org_id = app_current_org()
            ORDER BY i.submitted_at DESC;
        END $$;
        REVOKE ALL ON FUNCTION purchase_invoices_for_vendor() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION purchase_invoices_for_vendor() TO goxl_app;
"""


def upgrade() -> None:
    op.execute("DROP FUNCTION purchase_invoices_for_vendor();" + NEW)


def downgrade() -> None:
    op.execute("DROP FUNCTION purchase_invoices_for_vendor();" + OLD)
