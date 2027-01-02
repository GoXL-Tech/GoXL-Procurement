"""negotiation: a last-minute extension never brings the deadline forward

Before this, a bid inside the last-minute window set the deadline to "now + extension".
When the extension was shorter than the time still left (say a 10-minute window and a
2-minute extension, with a bid at 9 minutes to go), the auction ended 7 minutes EARLY,
which cuts time from every other vendor. The deadline now only ever moves later:
the later of the current deadline and "now + extension".

Revision ID: neg_0002
Revises: neg_0001
Create Date: 2027-01-02
"""

from alembic import op

revision = "neg_0002"
down_revision = "neg_0001"
branch_labels = None
depends_on = None

KIND = "coalesce(current_setting('app.org_kind', true), '')"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION negotiation_bid_submit(
          p_id uuid, p_round uuid, p_rate bigint, p_remarks text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE
          me uuid := app_current_org();
          r negotiation_rounds%ROWTYPE;
          n negotiations%ROWTYPE;
          v negotiation_vendors%ROWTYPE;
          s negotiation_settings%ROWTYPE;
          cur_basic bigint;
          most bigint;
          landed bigint;
        BEGIN
          IF {KIND} <> 'vendor' OR me IS NULL THEN
            RAISE EXCEPTION 'for vendors only';
          END IF;
          IF p_rate IS NULL OR p_rate < 1 THEN
            RETURN 'the revised rate must be above zero';
          END IF;
          SELECT * INTO r FROM negotiation_rounds WHERE id = p_round FOR UPDATE;
          IF NOT FOUND OR NOT (me = ANY (r.invited)) THEN
            RETURN 'not_found';
          END IF;
          SELECT * INTO n FROM negotiations WHERE id = r.negotiation_id;
          IF n.status <> 'open' OR r.closed_at IS NOT NULL OR r.deadline_at <= now() THEN
            RETURN 'this round is closed';
          END IF;
          SELECT * INTO v FROM negotiation_vendors
            WHERE negotiation_id = n.id AND vendor_org_id = me;
          SELECT c.basic_rate_paise INTO cur_basic
            FROM negotiation_current_rates(n.id) c WHERE c.vendor_org_id = me;
          SELECT * INTO s FROM negotiation_settings WHERE org_id = n.org_id;
          most := cur_basic - 1;
          IF FOUND AND s.min_drop_bp > 0 THEN
            most := floor(cur_basic * (10000 - s.min_drop_bp) / 10000.0);
          END IF;
          IF p_rate > most THEN
            RETURN 'the revised rate must be below your current rate'
              || CASE WHEN most < cur_basic - 1
                      THEN ' by at least ' || to_char(s.min_drop_bp / 100.0, 'FM990.09') || '%' ELSE '' END;
          END IF;
          landed := round((round(p_rate * v.quantity) + v.freight_paise
                           + v.other_charges_paise) / v.quantity);
          INSERT INTO negotiation_bids (id, org_id, round_id, negotiation_id, vendor_org_id,
                                        basic_rate_paise, landed_rate_paise, remarks)
          VALUES (p_id, n.org_id, r.id, n.id, me, p_rate, landed, p_remarks);
          IF s.org_id IS NOT NULL AND s.extend_minutes > 0
             AND r.deadline_at - now() < make_interval(mins => s.extend_window_minutes) THEN
            UPDATE negotiation_rounds
              SET deadline_at = greatest(deadline_at,
                                         now() + make_interval(mins => s.extend_minutes))
              WHERE id = r.id;
          END IF;
          RETURN NULL;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION negotiation_bid_submit(
          p_id uuid, p_round uuid, p_rate bigint, p_remarks text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE
          me uuid := app_current_org();
          r negotiation_rounds%ROWTYPE;
          n negotiations%ROWTYPE;
          v negotiation_vendors%ROWTYPE;
          s negotiation_settings%ROWTYPE;
          cur_basic bigint;
          most bigint;
          landed bigint;
        BEGIN
          IF {KIND} <> 'vendor' OR me IS NULL THEN
            RAISE EXCEPTION 'for vendors only';
          END IF;
          IF p_rate IS NULL OR p_rate < 1 THEN
            RETURN 'the revised rate must be above zero';
          END IF;
          SELECT * INTO r FROM negotiation_rounds WHERE id = p_round FOR UPDATE;
          IF NOT FOUND OR NOT (me = ANY (r.invited)) THEN
            RETURN 'not_found';
          END IF;
          SELECT * INTO n FROM negotiations WHERE id = r.negotiation_id;
          IF n.status <> 'open' OR r.closed_at IS NOT NULL OR r.deadline_at <= now() THEN
            RETURN 'this round is closed';
          END IF;
          SELECT * INTO v FROM negotiation_vendors
            WHERE negotiation_id = n.id AND vendor_org_id = me;
          SELECT c.basic_rate_paise INTO cur_basic
            FROM negotiation_current_rates(n.id) c WHERE c.vendor_org_id = me;
          SELECT * INTO s FROM negotiation_settings WHERE org_id = n.org_id;
          most := cur_basic - 1;
          IF FOUND AND s.min_drop_bp > 0 THEN
            most := floor(cur_basic * (10000 - s.min_drop_bp) / 10000.0);
          END IF;
          IF p_rate > most THEN
            RETURN 'the revised rate must be below your current rate'
              || CASE WHEN most < cur_basic - 1
                      THEN ' by at least ' || to_char(s.min_drop_bp / 100.0, 'FM990.09') || '%' ELSE '' END;
          END IF;
          landed := round((round(p_rate * v.quantity) + v.freight_paise
                           + v.other_charges_paise) / v.quantity);
          INSERT INTO negotiation_bids (id, org_id, round_id, negotiation_id, vendor_org_id,
                                        basic_rate_paise, landed_rate_paise, remarks)
          VALUES (p_id, n.org_id, r.id, n.id, me, p_rate, landed, p_remarks);
          IF s.org_id IS NOT NULL AND s.extend_minutes > 0
             AND r.deadline_at - now() < make_interval(mins => s.extend_window_minutes) THEN
            UPDATE negotiation_rounds
              SET deadline_at = now() + make_interval(mins => s.extend_minutes)
              WHERE id = r.id;
          END IF;
          RETURN NULL;
        END $$;
        """
    )
