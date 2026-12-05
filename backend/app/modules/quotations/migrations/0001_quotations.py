"""quotations: a vendor's sealed quote against an RFQ, and the award made from them

One quote per vendor per RFQ. An RFQ carries exactly one item, so a quote is one rate plus
its charges and there are no quote lines.

The computed figures - basic value, landed value, landed rate, GST, total - are written
once, when the quote is submitted, and never again. A comparative statement someone
approved must still read the same a month later, so the arithmetic is not redone on each
view. The rule behind those figures is `app.core.money` (BRG-Q2: nearest paisa, half up).

`org_id` is always the **buying** company: these are the buyer's records of what it was
offered. A vendor reaches its own quotes through `quotations_for_vendor()`, which refuses
any tenant context that is not a vendor - the same arrangement as
`rfq_invitations_for_vendor()`.

Revision ID: quo_0001
Revises:
Create Date: 2026-12-05
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "quo_0001"
down_revision = None
branch_labels = ("quotations",)
depends_on = ("rfq_0001", "org_0001", "ven_0001")

KIND = "coalesce(current_setting('app.org_kind', true), '')"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE quotations (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          rfq_id uuid NOT NULL REFERENCES rfqs (id) ON DELETE CASCADE,
          vendor_org_id uuid NOT NULL REFERENCES organisations (id),
          status varchar(16) NOT NULL DEFAULT 'submitted'
            CONSTRAINT ck_quotations_status CHECK (status IN ('submitted', 'withdrawn')),

          -- what the vendor offered
          basic_rate_paise bigint NOT NULL
            CONSTRAINT ck_quotations_rate CHECK (basic_rate_paise >= 0),
          gst_bp integer NOT NULL
            CONSTRAINT ck_quotations_gst CHECK (gst_bp BETWEEN 0 AND 10000),
          freight_paise bigint NOT NULL DEFAULT 0
            CONSTRAINT ck_quotations_freight CHECK (freight_paise >= 0),
          other_charges_paise bigint NOT NULL DEFAULT 0
            CONSTRAINT ck_quotations_other CHECK (other_charges_paise >= 0),
          delivery_days integer NOT NULL
            CONSTRAINT ck_quotations_delivery CHECK (delivery_days >= 0),
          validity_days integer NOT NULL
            CONSTRAINT ck_quotations_validity CHECK (validity_days > 0),
          advance_bp integer NOT NULL DEFAULT 0
            CONSTRAINT ck_quotations_advance CHECK (advance_bp BETWEEN 0 AND 10000),
          credit_days integer NOT NULL DEFAULT 0
            CONSTRAINT ck_quotations_credit CHECK (credit_days >= 0),
          technical_compliance varchar(16) NOT NULL
            CONSTRAINT ck_quotations_compliance
            CHECK (technical_compliance IN ('compliant', 'deviation', 'non_compliant')),
          make_brand varchar(200),
          remarks text,

          -- computed at submission, from app.core.money, and then left alone
          quantity numeric(18, 3) NOT NULL
            CONSTRAINT ck_quotations_quantity CHECK (quantity > 0),
          basic_value_paise bigint NOT NULL
            CONSTRAINT ck_quotations_basic_value CHECK (basic_value_paise >= 0),
          landed_value_paise bigint NOT NULL
            CONSTRAINT ck_quotations_landed_value CHECK (landed_value_paise >= 0),
          landed_rate_paise bigint NOT NULL
            CONSTRAINT ck_quotations_landed_rate CHECK (landed_rate_paise >= 0),
          gst_amount_paise bigint NOT NULL
            CONSTRAINT ck_quotations_gst_amount CHECK (gst_amount_paise >= 0),
          total_paise bigint NOT NULL
            CONSTRAINT ck_quotations_total CHECK (total_paise >= 0),

          submitted_at timestamptz NOT NULL DEFAULT now(),
          withdrawn_at timestamptz,
          -- one quote per vendor per RFQ: a revision belongs to a negotiation round (BR-304)
          CONSTRAINT uq_quotations_vendor UNIQUE (rfq_id, vendor_org_id)
        );
        CREATE INDEX ix_quotations_rank ON quotations (rfq_id, landed_rate_paise);
        CREATE INDEX ix_quotations_vendor ON quotations (vendor_org_id);

        CREATE TABLE quotation_awards (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          rfq_id uuid NOT NULL REFERENCES rfqs (id) ON DELETE CASCADE,
          quotation_id uuid NOT NULL REFERENCES quotations (id),
          -- the rank the awarded quote held when the decision was made, so the record
          -- still explains itself if a later quote would have changed the order
          awarded_rank integer NOT NULL
            CONSTRAINT ck_awards_rank CHECK (awarded_rank >= 1),
          quotes_compared integer NOT NULL
            CONSTRAINT ck_awards_compared CHECK (quotes_compared >= 1),
          reason varchar(1000),
          below_min_quotes_reason varchar(1000),
          status varchar(16) NOT NULL DEFAULT 'pending_approval'
            CONSTRAINT ck_awards_status
            CHECK (status IN ('pending_approval', 'approved', 'rejected', 'withdrawn')),
          approval_id uuid,
          decided_by uuid NOT NULL,
          decided_at timestamptz NOT NULL DEFAULT now(),
          settled_at timestamptz,
          -- one award per RFQ; a rejected or withdrawn one is replaced, not duplicated
          CONSTRAINT uq_awards_rfq UNIQUE (rfq_id)
        );
        CREATE INDEX ix_awards_approval ON quotation_awards (approval_id);
        """
    )
    for table in ("quotations", "quotation_awards"):
        op.execute(enable_rls(table, {f"{table}_tenant": ("ALL", TENANT)}))
        op.execute(grant_app(table, ["SELECT", "INSERT", "UPDATE", "DELETE"]))

    # The vendor's own quotes. A vendor is a different tenant from the buyer that owns the
    # row, so row-level security cannot serve this read; the function does the narrowing
    # itself and refuses anyone who is not a vendor.
    op.execute(
        f"""
        CREATE FUNCTION quotations_for_vendor()
        RETURNS TABLE (id uuid, company_org_id uuid, rfq_id uuid, quantity numeric,
                       status text, basic_rate_paise bigint, gst_bp integer,
                       freight_paise bigint, other_charges_paise bigint,
                       delivery_days integer, validity_days integer, advance_bp integer,
                       credit_days integer, technical_compliance text, make_brand text,
                       remarks text, landed_value_paise bigint, landed_rate_paise bigint,
                       gst_amount_paise bigint, total_paise bigint,
                       submitted_at timestamptz)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF {KIND} <> 'vendor' OR app_current_org() IS NULL THEN
            RAISE EXCEPTION 'for vendors only';
          END IF;
          RETURN QUERY
            SELECT q.id, q.org_id, q.rfq_id, q.quantity, q.status::text,
                   q.basic_rate_paise, q.gst_bp, q.freight_paise, q.other_charges_paise,
                   q.delivery_days, q.validity_days, q.advance_bp, q.credit_days,
                   q.technical_compliance::text, q.make_brand::text, q.remarks,
                   q.landed_value_paise, q.landed_rate_paise, q.gst_amount_paise,
                   q.total_paise, q.submitted_at
            FROM quotations q
            WHERE q.vendor_org_id = app_current_org()
            ORDER BY q.submitted_at DESC;
        END $$;
        REVOKE ALL ON FUNCTION quotations_for_vendor() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION quotations_for_vendor() TO goxl_app;
        """
    )

    # Submitting a quote: the vendor writes a row into the buying company's table, which
    # row-level security alone cannot allow, because the vendor is a different tenant.
    #
    # Everything the vendor must not be trusted to supply - whose RFQ this is, and the
    # quantity it is quoting for - is passed in by the service after asking `rfq` through
    # its own published vendor function. This module never reads the `rfqs` table: that
    # table belongs to RFQ Management, and a module may only touch what it owns.
    op.execute(
        f"""
        CREATE FUNCTION quotation_submit(
          p_id uuid, p_org uuid, p_rfq uuid, p_quantity numeric, p_rate bigint,
          p_gst integer, p_freight bigint, p_other bigint, p_delivery integer,
          p_validity integer, p_advance integer, p_credit integer, p_compliance text,
          p_make text, p_remarks text, p_basic bigint, p_landed bigint,
          p_landed_rate bigint, p_gst_amount bigint, p_total bigint)
        RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF {KIND} <> 'vendor' OR app_current_org() IS NULL THEN
            RAISE EXCEPTION 'for vendors only';
          END IF;
          INSERT INTO quotations (
            id, org_id, rfq_id, vendor_org_id, basic_rate_paise, gst_bp, freight_paise,
            other_charges_paise, delivery_days, validity_days, advance_bp, credit_days,
            technical_compliance, make_brand, remarks, quantity, basic_value_paise,
            landed_value_paise, landed_rate_paise, gst_amount_paise, total_paise)
          VALUES (
            p_id, p_org, p_rfq, app_current_org(), p_rate, p_gst, p_freight, p_other,
            p_delivery, p_validity, p_advance, p_credit, p_compliance, p_make, p_remarks,
            p_quantity, p_basic, p_landed, p_landed_rate, p_gst_amount, p_total);
        END $$;
        REVOKE ALL ON FUNCTION quotation_submit(
          uuid, uuid, uuid, numeric, bigint, integer, bigint, bigint, integer, integer,
          integer, integer, text, text, text, bigint, bigint, bigint, bigint, bigint)
          FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION quotation_submit(
          uuid, uuid, uuid, numeric, bigint, integer, bigint, bigint, integer, integer,
          integer, integer, text, text, text, bigint, bigint, bigint, bigint, bigint)
          TO goxl_app;
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP FUNCTION quotation_submit("
        "uuid, uuid, uuid, numeric, bigint, integer, bigint, bigint, integer, integer,"
        " integer, integer, text, text, text, bigint, bigint, bigint, bigint, bigint)"
    )
    op.execute("DROP FUNCTION quotations_for_vendor()")
    op.execute("DROP TABLE quotation_awards, quotations")
