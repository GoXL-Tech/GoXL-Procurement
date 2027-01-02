"""purchase orders: the company's standard terms, and what the company records for a vendor

- **Standard terms**: warranty, late delivery, inspection and the rest, written once for the
  company. Each order keeps the terms of the day it was issued; a later change never
  rewrites a contract already sent.
- **Recorded by the company**: a vendor who does not use the portal confirms by telephone.
  Whoever buys may record that, and the dispatch with its vehicle, and the order says so.

Revision ID: po_0007
Revises: po_0006
Create Date: 2027-01-02
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "po_0007"
down_revision = "po_0006"
branch_labels = None
depends_on = None

KIND = "coalesce(current_setting('app.org_kind', true), '')"
GUARD = f"""IF {KIND} <> 'vendor' OR app_current_org() IS NULL THEN
            RAISE EXCEPTION 'for vendors only';
          END IF;"""


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE purchase_order_terms (
          org_id uuid PRIMARY KEY REFERENCES organisations (id),
          terms jsonb NOT NULL,
          updated_by uuid NOT NULL,
          updated_at timestamptz NOT NULL DEFAULT now()
        );
        ALTER TABLE purchase_orders
          ADD COLUMN terms jsonb NOT NULL DEFAULT '{}'::jsonb,
          ADD COLUMN dispatch_vehicle varchar(40),
          ADD COLUMN acknowledged_for_vendor boolean NOT NULL DEFAULT false,
          ADD COLUMN dispatch_for_vendor boolean NOT NULL DEFAULT false;
        """
    )
    op.execute(enable_rls("purchase_order_terms", {"purchase_order_terms_tenant": ("ALL", TENANT)}))
    op.execute(grant_app("purchase_order_terms", ["SELECT", "INSERT", "UPDATE"]))
    op.execute(
        f"""
        CREATE FUNCTION purchase_order_extras_for_vendor()
        RETURNS TABLE (id uuid, terms jsonb, dispatch_vehicle text)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          {GUARD}
          RETURN QUERY SELECT p.id, p.terms, p.dispatch_vehicle::text FROM purchase_orders p
            WHERE p.vendor_org_id = app_current_org();
        END $$;
        REVOKE ALL ON FUNCTION purchase_order_extras_for_vendor() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION purchase_order_extras_for_vendor() TO goxl_app;

        CREATE FUNCTION purchase_order_record_vehicle(p_po uuid, p_vehicle text) RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          {GUARD}
          UPDATE purchase_orders SET dispatch_vehicle = p_vehicle
            WHERE id = p_po AND vendor_org_id = app_current_org() AND dispatched_on IS NOT NULL;
        END $$;
        REVOKE ALL ON FUNCTION purchase_order_record_vehicle(uuid, text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION purchase_order_record_vehicle(uuid, text) TO goxl_app;
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION purchase_order_record_vehicle(uuid, text)")
    op.execute("DROP FUNCTION purchase_order_extras_for_vendor()")
    op.execute(
        "ALTER TABLE purchase_orders DROP COLUMN terms, DROP COLUMN dispatch_vehicle,"
        " DROP COLUMN acknowledged_for_vendor, DROP COLUMN dispatch_for_vendor"
    )
    op.execute("DROP TABLE purchase_order_terms")
