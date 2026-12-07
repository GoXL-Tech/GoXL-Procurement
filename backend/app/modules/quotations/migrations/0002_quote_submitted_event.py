"""quotations: a vendor's submission now reaches the buying company's event stream

`quotation_submit` writes the quotation into the buyer's tenant, because a vendor is its
own tenant and row-level security would refuse the INSERT. Until now the event stopped
there: `app.core.events.publish` runs as the application role and the outbox accepts only
the writing session's own organisation, so `quotations.quote_submitted` was documented as
a gap rather than published. Core migration 0003 added the one guarded way across, and
this replaces the function so it publishes the fact in the same transaction as the
quotation itself — an event exists if and only if the quote was saved.

**The payload carries no commercial terms.** BR-304 seals a quotation until the RFQ's
deadline passes; an event stream is read by consumers that have no idea about deadlines,
so the rate, the landed value and the terms are not in it. What it carries is what the
buyer may already know from the RFQ queue's live count: that an RFQ received a quotation,
and from which of the vendors it invited.

Revision ID: quo_0002
Revises: quo_0001
Create Date: 2026-12-07
"""

from alembic import op

revision = "quo_0002"
down_revision = "quo_0001"
branch_labels = None
depends_on = ("core_0003",)

KIND = "coalesce(current_setting('app.org_kind', true), '')"

BODY = """
        CREATE OR REPLACE FUNCTION quotation_submit(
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
          {PUBLISH}
        END $$;
"""

PUBLISH = """PERFORM outbox_publish_on_behalf(
            p_org, 'quotations', 'quotations.quote_submitted', 1,
            jsonb_build_object(
              'rfq_id', p_rfq, 'quotation_id', p_id, 'vendor_org_id', app_current_org()));"""


def upgrade() -> None:
    op.execute(BODY.format(KIND=KIND, PUBLISH=PUBLISH))


def downgrade() -> None:
    op.execute(BODY.format(KIND=KIND, PUBLISH=""))
