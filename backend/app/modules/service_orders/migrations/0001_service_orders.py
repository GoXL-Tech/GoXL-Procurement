"""service_orders: service / work orders and running-account (RA) bills, part 1

Source: the reference prototype's Service Orders screen (order, lines from the Service
Master, GST / TDS / retention %, payment days, RA bills on measured and certified quantity:
Submitted -> Certified -> PM approved), journey PDF p.29 (vendors submit RA bills for service
orders in the Vendor Portal).

- service_orders: one order per vendor; its lines are copied from the Service Master when the
  order is created and frozen once it is released.
- ra_bills / ra_bill_lines: a bill for the quantity done so far, never more than each line's
  balance. Amounts are worked out when the bill is submitted (and again if the certifier
  corrects the measurement), in paise.
- service_orders_for_vendor(): the vendor's own released orders, across companies (vendor
  context only).
- Forced RLS on org_id everywhere.

Revision ID: so_0001
Revises:
Create Date: 2026-12-03
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "so_0001"
down_revision = None
branch_labels = ("service_orders",)
depends_on = ("org_0001", "core_0001")

ORDER_STATUS = (
    "('draft', 'pending_approval', 'approved', 'rejected', 'released', 'acknowledged',"
    " 'in_progress', 'completed', 'closed', 'cancelled')"
)
BILL_STATUS = (
    "('submitted', 'certified', 'approved', 'rejected', 'invoiced', 'in_finance', 'cleared',"
    " 'paid')"
)
KIND = "coalesce(current_setting('app.org_kind', true), '')"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE service_orders (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          order_no varchar(20) NOT NULL,
          vendor_org_id uuid NOT NULL REFERENCES organisations (id),
          project_id uuid,
          site varchar(200),
          title varchar(200) NOT NULL,
          scope varchar(4000),
          gst_bp integer NOT NULL CHECK (gst_bp BETWEEN 0 AND 2800),
          tds_bp integer NOT NULL DEFAULT 0 CHECK (tds_bp BETWEEN 0 AND 3000),
          retention_bp integer NOT NULL DEFAULT 0 CHECK (retention_bp BETWEEN 0 AND 2500),
          pay_days integer NOT NULL DEFAULT 30 CHECK (pay_days BETWEEN 0 AND 365),
          start_date date,
          end_date date,
          terms varchar(2000),
          value_paise bigint NOT NULL DEFAULT 0 CHECK (value_paise >= 0),
          status varchar(20) NOT NULL DEFAULT 'draft' CHECK (status IN {ORDER_STATUS}),
          approval_request_id uuid,
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          released_by uuid,
          released_at timestamptz,
          acknowledged_by uuid,
          acknowledged_at timestamptz,
          completed_by uuid,
          completed_at timestamptz,
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_service_orders_no UNIQUE (org_id, order_no),
          CONSTRAINT ck_service_orders_dates CHECK (end_date IS NULL OR start_date IS NULL
                                                   OR end_date >= start_date)
        );
        CREATE INDEX ix_service_orders_vendor ON service_orders (vendor_org_id, status);

        CREATE TABLE service_order_lines (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          order_id uuid NOT NULL REFERENCES service_orders (id),
          line_no smallint NOT NULL CHECK (line_no > 0),
          item_id uuid NOT NULL,
          service_code varchar(40) NOT NULL,
          title varchar(200) NOT NULL,
          unit varchar(16) NOT NULL,
          sac_code varchar(8),
          qty numeric(14, 3) NOT NULL CHECK (qty > 0),
          rate_paise bigint NOT NULL CHECK (rate_paise > 0),
          CONSTRAINT uq_service_order_lines UNIQUE (order_id, line_no),
          CONSTRAINT uq_service_order_items UNIQUE (order_id, item_id)
        );

        CREATE TABLE ra_bills (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          order_id uuid NOT NULL REFERENCES service_orders (id),
          bill_no varchar(32) NOT NULL,
          bill_date date NOT NULL,
          submitted_by uuid NOT NULL,
          submitted_by_vendor boolean NOT NULL,
          note varchar(1000),
          status varchar(12) NOT NULL DEFAULT 'submitted' CHECK (status IN {BILL_STATUS}),
          taxable_paise bigint NOT NULL CHECK (taxable_paise > 0),
          gst_paise bigint NOT NULL CHECK (gst_paise >= 0),
          tds_paise bigint NOT NULL CHECK (tds_paise >= 0),
          retention_paise bigint NOT NULL CHECK (retention_paise >= 0),
          net_paise bigint NOT NULL,
          certified_by uuid,
          certified_at timestamptz,
          certify_note varchar(1000),
          measurement_corrected boolean NOT NULL DEFAULT false,
          approved_by uuid,
          approved_at timestamptz,
          rejected_by uuid,
          rejected_at timestamptz,
          reject_reason varchar(1000),
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_ra_bills_no UNIQUE (org_id, bill_no)
        );

        CREATE TABLE ra_bill_lines (
          bill_id uuid NOT NULL REFERENCES ra_bills (id),
          org_id uuid NOT NULL REFERENCES organisations (id),
          order_line_id uuid NOT NULL REFERENCES service_order_lines (id),
          qty numeric(14, 3) NOT NULL CHECK (qty > 0),
          amount_paise bigint NOT NULL CHECK (amount_paise > 0),
          PRIMARY KEY (bill_id, order_line_id)
        );

        -- The vendor's own released orders, across the companies it works with.
        CREATE FUNCTION service_orders_for_vendor()
        RETURNS TABLE (id uuid, company_org_id uuid, order_no text, title text, site text,
                       status text, value_paise bigint, pay_days integer, start_date date,
                       end_date date, released_at timestamptz, acknowledged_at timestamptz)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF {KIND} <> 'vendor' OR app_current_org() IS NULL THEN
            RAISE EXCEPTION 'for vendors only';
          END IF;
          RETURN QUERY
            SELECT o.id, o.org_id, o.order_no::text, o.title::text, o.site::text,
                   o.status::text, o.value_paise, o.pay_days, o.start_date, o.end_date,
                   o.released_at, o.acknowledged_at
            FROM service_orders o
            WHERE o.vendor_org_id = app_current_org()
              AND o.status IN ('released', 'acknowledged', 'in_progress', 'completed', 'closed')
            ORDER BY o.released_at DESC;
        END $$;
        REVOKE ALL ON FUNCTION service_orders_for_vendor() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION service_orders_for_vendor() TO goxl_app;
        """
    )
    for table, privileges in (
        ("service_orders", ["SELECT", "INSERT", "UPDATE"]),
        ("service_order_lines", ["SELECT", "INSERT", "DELETE"]),
        ("ra_bills", ["SELECT", "INSERT", "UPDATE"]),
        ("ra_bill_lines", ["SELECT", "INSERT", "DELETE"]),
    ):
        policies = {
            f"{table}_tenant_select": ("SELECT", TENANT),
            f"{table}_tenant_insert": ("INSERT", TENANT),
        }
        if "UPDATE" in privileges:
            policies[f"{table}_tenant_update"] = ("UPDATE", TENANT)
        if "DELETE" in privileges:
            policies[f"{table}_tenant_delete"] = ("DELETE", TENANT)
        op.execute(enable_rls(table, policies))
        op.execute(grant_app(table, privileges))


def downgrade() -> None:
    raise NotImplementedError("restore from backup to go back before so_0001")
