"""rfq: the vendor's RFQ inbox (Vendor Portal, contract X2's read side)

A vendor belongs to its own organisation, so row-level security never shows it a buyer's
RFQ. This one read-only function does: the RFQs **released** to the signed-in vendor, across
the companies it works with. Never a draft or one pending release (journey PDF screen 14,
prototype: `status !== 'Pending Release'`), never the other vendors invited, and nothing the
vendor could change.

Revision ID: rfq_0002
Revises: rfq_0001
Create Date: 2026-12-04
"""

from alembic import op

revision = "rfq_0002"
down_revision = "rfq_0001"
branch_labels = None
depends_on = None

KIND = "coalesce(current_setting('app.org_kind', true), '')"


def upgrade() -> None:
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


def downgrade() -> None:
    op.execute("DROP FUNCTION rfq_invitations_for_vendor()")
