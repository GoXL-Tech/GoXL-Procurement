"""rfq: several items sent to the same vendors together

Each item keeps an RFQ of its own, so each has its own rates, its own lowest quote and its own
order. Those sent together carry the id of the first one; a vendor quotes them on one form.

Revision ID: rfq_0005
Revises: rfq_0004
Create Date: 2027-01-02
"""

from alembic import op

revision = "rfq_0005"
down_revision = "rfq_0004"
branch_labels = None
depends_on = None

KIND = "coalesce(current_setting('app.org_kind', true), '')"


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE rfqs ADD COLUMN package_id uuid;
        CREATE INDEX ix_rfqs_package ON rfqs (package_id) WHERE package_id IS NOT NULL;
        DROP FUNCTION rfq_invitations_for_vendor();
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION rfq_invitations_for_vendor()
        RETURNS TABLE (id uuid, company_org_id uuid, number text, description text, uom text,
                       quantity numeric, category text, required_by date,
                       quotation_deadline date, status text, send_via text,
                       commercial_terms text, released_at timestamptz, closed_at timestamptz,
                       invited_at timestamptz, reminded_at timestamptz, package_id uuid)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF {KIND} <> 'vendor' OR app_current_org() IS NULL THEN
            RAISE EXCEPTION 'for vendors only';
          END IF;
          RETURN QUERY
            SELECT r.id, r.org_id, r.number::text, r.description::text, r.uom::text,
                   r.quantity, r.category::text, r.required_by, r.quotation_deadline,
                   r.status::text, r.send_via::text, r.commercial_terms, r.released_at,
                   r.closed_at, v.invited_at, v.reminded_at, r.package_id
            FROM rfq_vendors v JOIN rfqs r ON r.id = v.rfq_id
            WHERE v.vendor_org_id = app_current_org()
              AND v.invited_at IS NOT NULL
              AND r.released_at IS NOT NULL
              AND r.status IN ('open', 'closed')
            ORDER BY r.released_at DESC;
        END $$;
        REVOKE ALL ON FUNCTION rfq_invitations_for_vendor() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION rfq_invitations_for_vendor() TO goxl_app;
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION rfq_invitations_for_vendor()")
    op.execute(
        f"""
        CREATE FUNCTION rfq_invitations_for_vendor()
        RETURNS TABLE (id uuid, company_org_id uuid, number text, description text, uom text,
                       quantity numeric, category text, required_by date,
                       quotation_deadline date, status text, send_via text,
                       commercial_terms text, released_at timestamptz, closed_at timestamptz,
                       invited_at timestamptz, reminded_at timestamptz)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF {KIND} <> 'vendor' OR app_current_org() IS NULL THEN
            RAISE EXCEPTION 'for vendors only';
          END IF;
          RETURN QUERY
            SELECT r.id, r.org_id, r.number::text, r.description::text, r.uom::text,
                   r.quantity, r.category::text, r.required_by, r.quotation_deadline,
                   r.status::text, r.send_via::text, r.commercial_terms, r.released_at,
                   r.closed_at, v.invited_at, v.reminded_at
            FROM rfq_vendors v JOIN rfqs r ON r.id = v.rfq_id
            WHERE v.vendor_org_id = app_current_org()
              AND v.invited_at IS NOT NULL
              AND r.released_at IS NOT NULL
              AND r.status IN ('open', 'closed')
            ORDER BY r.released_at DESC;
        END $$;
        REVOKE ALL ON FUNCTION rfq_invitations_for_vendor() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION rfq_invitations_for_vendor() TO goxl_app;
        """
    )
    op.execute("ALTER TABLE rfqs DROP COLUMN package_id")
