"""purchase_orders: the order the approved award turns into

Nobody types a purchase order. The founder's rule is that *final award approval generates
the PO automatically* (BR-401), so a row here is written by the relay handler when the
`order` ladder approves an award, from the quotation that award chose. There is no insert
path a browser can reach.

Every commercial figure is **copied** onto the PO and its line, and the computed values
are copied too rather than recomputed. The purchase order is the contract: a later change
to the quotation, the RFQ or the requisition must not alter what was ordered.

`purchase_order_lines` holds one row today, because an RFQ carries one item. It exists as
a table because Aarya's GRN and three-way match read lines (contract X5), and bulk orders
and call-offs will add more; one line reads through the same interface as twelve.

`org_id` is always the **buying** company. A vendor reaches its own orders through
`purchase_orders_for_vendor()` and confirms one through `purchase_order_acknowledge()`,
both of which refuse any tenant context that is not a vendor - the same arrangement as
`rfq_invitations_for_vendor()` and `quotations_for_vendor()`.

Revision ID: po_0001
Revises:
Create Date: 2026-12-05
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "po_0001"
down_revision = None
branch_labels = ("purchase_orders",)
depends_on = ("quo_0001", "prj_0001")

KIND = "coalesce(current_setting('app.org_kind', true), '')"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE purchase_orders (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          number varchar(32) NOT NULL,
          version integer NOT NULL DEFAULT 1
            CONSTRAINT ck_po_version CHECK (version >= 1),
          -- where it came from, so the chain back to the requisition is never guesswork
          rfq_id uuid NOT NULL REFERENCES rfqs (id),
          quotation_id uuid NOT NULL REFERENCES quotations (id),
          award_id uuid NOT NULL REFERENCES quotation_awards (id),
          approval_id uuid NOT NULL,
          project_id uuid NOT NULL REFERENCES projects (id),
          vendor_org_id uuid NOT NULL REFERENCES organisations (id),

          status varchar(16) NOT NULL DEFAULT 'issued'
            CONSTRAINT ck_po_status
            CHECK (status IN ('issued', 'acknowledged', 'cancelled', 'closed')),

          -- the commercial terms, copied from the quotation that was approved
          gst_bp integer NOT NULL
            CONSTRAINT ck_po_gst CHECK (gst_bp BETWEEN 0 AND 10000),
          freight_paise bigint NOT NULL DEFAULT 0
            CONSTRAINT ck_po_freight CHECK (freight_paise >= 0),
          other_charges_paise bigint NOT NULL DEFAULT 0
            CONSTRAINT ck_po_other CHECK (other_charges_paise >= 0),
          advance_bp integer NOT NULL DEFAULT 0
            CONSTRAINT ck_po_advance CHECK (advance_bp BETWEEN 0 AND 10000),
          credit_days integer NOT NULL DEFAULT 0
            CONSTRAINT ck_po_credit CHECK (credit_days >= 0),
          delivery_days integer NOT NULL
            CONSTRAINT ck_po_delivery CHECK (delivery_days >= 0),
          delivery_due date NOT NULL,
          basic_value_paise bigint NOT NULL
            CONSTRAINT ck_po_basic CHECK (basic_value_paise >= 0),
          landed_value_paise bigint NOT NULL
            CONSTRAINT ck_po_landed CHECK (landed_value_paise >= 0),
          gst_amount_paise bigint NOT NULL
            CONSTRAINT ck_po_gst_amount CHECK (gst_amount_paise >= 0),
          total_paise bigint NOT NULL
            CONSTRAINT ck_po_total CHECK (total_paise >= 0),

          -- who awarded it; the PO itself was raised by the approval, not by a person
          awarded_by uuid NOT NULL,
          issued_at timestamptz NOT NULL DEFAULT now(),
          acknowledged_at timestamptz,
          acknowledged_by uuid,
          dispatched_on date,
          dispatch_reference varchar(100),
          dispatch_recorded_at timestamptz,
          cancelled_at timestamptz,
          cancelled_by uuid,
          cancel_reason varchar(1000),
          closed_at timestamptz,
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_po_number UNIQUE (org_id, number),
          -- one purchase order per approved award: the handler may be delivered twice
          CONSTRAINT uq_po_award UNIQUE (award_id),
          CONSTRAINT ck_po_cancel_reason
            CHECK (status <> 'cancelled' OR cancel_reason IS NOT NULL)
        );
        CREATE INDEX ix_po_project ON purchase_orders (project_id, status);
        CREATE INDEX ix_po_vendor ON purchase_orders (vendor_org_id, status);
        CREATE INDEX ix_po_due ON purchase_orders (org_id, delivery_due)
          WHERE status IN ('issued', 'acknowledged');

        CREATE TABLE purchase_order_lines (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          po_id uuid NOT NULL REFERENCES purchase_orders (id) ON DELETE CASCADE,
          line_ref integer NOT NULL
            CONSTRAINT ck_po_lines_ref CHECK (line_ref >= 1),
          -- what the requisition asked for: 'material' with an item, or 'small_store'
          item_kind varchar(16) NOT NULL
            CONSTRAINT ck_po_lines_kind CHECK (item_kind IN ('material', 'small_store')),
          item_ref uuid,
          project_line_id uuid,
          description varchar(300) NOT NULL,
          uom varchar(16) NOT NULL,
          quantity numeric(18, 3) NOT NULL
            CONSTRAINT ck_po_lines_quantity CHECK (quantity > 0),
          basic_rate_paise bigint NOT NULL
            CONSTRAINT ck_po_lines_rate CHECK (basic_rate_paise >= 0),
          gst_bp integer NOT NULL
            CONSTRAINT ck_po_lines_gst CHECK (gst_bp BETWEEN 0 AND 10000),
          basic_value_paise bigint NOT NULL
            CONSTRAINT ck_po_lines_value CHECK (basic_value_paise >= 0),
          CONSTRAINT uq_po_lines_ref UNIQUE (po_id, line_ref)
        );
        CREATE INDEX ix_po_lines_po ON purchase_order_lines (po_id);

        CREATE FUNCTION po_next_number(p_org uuid, p_year integer)
        RETURNS text LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = public, pg_temp AS $$
        DECLARE n integer; prefix text;
        BEGIN
          prefix := 'PO-' || p_year::text;
          PERFORM pg_advisory_xact_lock(hashtext('po:' || p_org::text));
          SELECT count(*) + 1 INTO n FROM purchase_orders
            WHERE org_id = p_org AND number LIKE prefix || '-%';
          RETURN prefix || '-' || lpad(n::text, 4, '0');
        END $$;
        """
    )
    for table in ("purchase_orders", "purchase_order_lines"):
        op.execute(enable_rls(table, {f"{table}_tenant": ("ALL", TENANT)}))
        op.execute(grant_app(table, ["SELECT", "INSERT", "UPDATE", "DELETE"]))
    op.execute("REVOKE ALL ON FUNCTION po_next_number(uuid, integer) FROM PUBLIC;")
    op.execute("GRANT EXECUTE ON FUNCTION po_next_number(uuid, integer) TO goxl_app;")

    # The vendor's own orders. A vendor is a different tenant from the company that owns
    # the row, so row-level security cannot serve this read: the function narrows on
    # `app_current_org()` itself and refuses anyone who is not a vendor. A cancelled order
    # is still returned - the vendor has to be able to see that it was withdrawn.
    op.execute(
        f"""
        CREATE FUNCTION purchase_orders_for_vendor()
        RETURNS TABLE (id uuid, company_org_id uuid, number text, version integer,
                       rfq_id uuid, status text, gst_bp integer, freight_paise bigint,
                       other_charges_paise bigint, advance_bp integer, credit_days integer,
                       delivery_days integer, delivery_due date,
                       basic_value_paise bigint, landed_value_paise bigint,
                       gst_amount_paise bigint, total_paise bigint,
                       issued_at timestamptz, acknowledged_at timestamptz,
                       dispatched_on date, dispatch_reference text,
                       cancelled_at timestamptz, cancel_reason text)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF {KIND} <> 'vendor' OR app_current_org() IS NULL THEN
            RAISE EXCEPTION 'for vendors only';
          END IF;
          RETURN QUERY
            SELECT p.id, p.org_id, p.number::text, p.version, p.rfq_id, p.status::text,
                   p.gst_bp, p.freight_paise, p.other_charges_paise, p.advance_bp,
                   p.credit_days, p.delivery_days, p.delivery_due, p.basic_value_paise,
                   p.landed_value_paise, p.gst_amount_paise, p.total_paise, p.issued_at,
                   p.acknowledged_at, p.dispatched_on, p.dispatch_reference::text,
                   p.cancelled_at, p.cancel_reason::text
            FROM purchase_orders p
            WHERE p.vendor_org_id = app_current_org()
            ORDER BY p.issued_at DESC;
        END $$;
        REVOKE ALL ON FUNCTION purchase_orders_for_vendor() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION purchase_orders_for_vendor() TO goxl_app;

        CREATE FUNCTION purchase_order_lines_for_vendor()
        RETURNS TABLE (po_id uuid, line_ref integer, description text, uom text,
                       quantity numeric, basic_rate_paise bigint, gst_bp integer,
                       basic_value_paise bigint)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF {KIND} <> 'vendor' OR app_current_org() IS NULL THEN
            RAISE EXCEPTION 'for vendors only';
          END IF;
          RETURN QUERY
            SELECT l.po_id, l.line_ref, l.description::text, l.uom::text, l.quantity,
                   l.basic_rate_paise, l.gst_bp, l.basic_value_paise
            FROM purchase_order_lines l JOIN purchase_orders p ON p.id = l.po_id
            WHERE p.vendor_org_id = app_current_org()
            ORDER BY l.line_ref;
        END $$;
        REVOKE ALL ON FUNCTION purchase_order_lines_for_vendor() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION purchase_order_lines_for_vendor() TO goxl_app;
        """
    )

    # The vendor's two writes on the buying company's row (BR-402 and the dispatch
    # details). Each is one fixed, narrow change to a PO that belongs to this vendor:
    # nothing else on the row can be reached this way.
    op.execute(
        f"""
        CREATE FUNCTION purchase_order_acknowledge(p_po uuid, p_user uuid)
        RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE moved uuid;
        BEGIN
          IF {KIND} <> 'vendor' OR app_current_org() IS NULL THEN
            RAISE EXCEPTION 'for vendors only';
          END IF;
          UPDATE purchase_orders
             SET status = 'acknowledged', acknowledged_at = now(),
                 acknowledged_by = p_user, updated_at = now()
           WHERE id = p_po AND vendor_org_id = app_current_org() AND status = 'issued'
          RETURNING id INTO moved;
          RETURN moved IS NOT NULL;
        END $$;
        REVOKE ALL ON FUNCTION purchase_order_acknowledge(uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION purchase_order_acknowledge(uuid, uuid) TO goxl_app;

        CREATE FUNCTION purchase_order_record_dispatch(
          p_po uuid, p_on date, p_reference text)
        RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE moved uuid;
        BEGIN
          IF {KIND} <> 'vendor' OR app_current_org() IS NULL THEN
            RAISE EXCEPTION 'for vendors only';
          END IF;
          UPDATE purchase_orders
             SET dispatched_on = p_on, dispatch_reference = p_reference,
                 dispatch_recorded_at = now(), updated_at = now()
           WHERE id = p_po AND vendor_org_id = app_current_org()
             AND status IN ('issued', 'acknowledged')
          RETURNING id INTO moved;
          RETURN moved IS NOT NULL;
        END $$;
        REVOKE ALL ON FUNCTION purchase_order_record_dispatch(uuid, date, text)
          FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION purchase_order_record_dispatch(uuid, date, text)
          TO goxl_app;
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION purchase_order_record_dispatch(uuid, date, text)")
    op.execute("DROP FUNCTION purchase_order_acknowledge(uuid, uuid)")
    op.execute("DROP FUNCTION purchase_order_lines_for_vendor()")
    op.execute("DROP FUNCTION purchase_orders_for_vendor()")
    op.execute("DROP FUNCTION po_next_number(uuid, integer)")
    op.execute("DROP TABLE purchase_order_lines, purchase_orders")
