"""negotiation: the founder questions become company rules; rounds remember their reminder

The founder questions in negotiation.md had defaults built in. Each buying company decides
them differently, so most are now rows of `negotiation_settings` (defaults as before):

- `vendor_sees`: in an auction, what a vendor sees besides its own rates - `rank` (its own
  rank, the default), `rank_and_lowest` (and the lowest landed rate among the invited, never
  whose), or `nothing`. Question 3.
- `max_rounds`: how many rounds a negotiation may have; 0 is no limit (the default). Q5.
- `simple_skips_approvals`: whether the Simple rule preset skips the two shortlist
  approvals (the default, as the prototype). Q6.
- `target_visible_to`: who in the company sees the internal target - `propose_or_run`
  (the default), `run_only` or `all_viewers`. Never a vendor (BR-311). Q8.
- `confirm_drop_bp`: a bid more than this far below the vendor's current rate is asked
  about once more; 0 never asks. Default 2000 (20 %). Q9.
- `tie_rule`: at the same rate, `first_reached` ranks the vendor that reached it first
  higher (the default), `shared` gives both the same rank. Q10.

`negotiation_rounds.reminded_at`: when the scheduler asked the invited vendors to bid before
the round closes, so each round is reminded once.

Revision ID: neg_0004
Revises: neg_0003
Create Date: 2027-01-02
"""

import importlib

from alembic import op

revision = "neg_0004"
down_revision = "neg_0003"
branch_labels = None
depends_on = None

KIND = "coalesce(current_setting('app.org_kind', true), '')"

REQUESTS = f"""
        CREATE FUNCTION negotiation_requests_for_vendor()
        RETURNS TABLE (round_id uuid, negotiation_id uuid, company_org_id uuid,
                       rfq_id uuid, rfq_number text, description text, uom text,
                       quantity numeric, round_no integer, kind text,
                       deadline_at timestamptz, open boolean, invited_count integer,
                       first_basic_rate_paise bigint, current_basic_rate_paise bigint,
                       current_landed_rate_paise bigint, my_rank integer,
                       bids_in_round integer, lowest_landed_rate_paise bigint)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE me uuid := app_current_org();
        BEGIN
          IF {KIND} <> 'vendor' OR me IS NULL THEN
            RAISE EXCEPTION 'for vendors only';
          END IF;
          RETURN QUERY
            SELECT r.id, n.id, n.org_id, n.rfq_id, n.rfq_number::text, n.description::text,
                   n.uom::text, n.quantity, r.round_no, r.kind::text, r.deadline_at,
                   (r.closed_at IS NULL AND r.deadline_at > now()
                    AND n.status = 'open'),
                   cardinality(r.invited), v.first_basic_rate_paise,
                   cur.basic_rate_paise, cur.landed_rate_paise,
                   CASE WHEN r.kind = 'auction'
                             AND coalesce(s.vendor_sees, 'rank') <> 'nothing' THEN (
                     SELECT 1 + count(*)::integer
                     FROM negotiation_current_rates(n.id) o
                     WHERE o.vendor_org_id = ANY (r.invited)
                       AND o.vendor_org_id <> me
                       AND (o.landed_rate_paise < cur.landed_rate_paise
                            OR (coalesce(s.tie_rule, 'first_reached') = 'first_reached'
                                AND o.landed_rate_paise = cur.landed_rate_paise
                                AND coalesce(o.reached_at, '-infinity')
                                    < coalesce(cur.reached_at, '-infinity')))
                   ) END,
                   (SELECT count(*)::integer FROM negotiation_bids b
                    WHERE b.round_id = r.id AND b.vendor_org_id = me),
                   CASE WHEN r.kind = 'auction' AND s.vendor_sees = 'rank_and_lowest' THEN (
                     SELECT min(o.landed_rate_paise) FROM negotiation_current_rates(n.id) o
                     WHERE o.vendor_org_id = ANY (r.invited)
                   ) END
            FROM negotiation_rounds r
            JOIN negotiations n ON n.id = r.negotiation_id
            JOIN negotiation_vendors v ON v.negotiation_id = n.id AND v.vendor_org_id = me
            JOIN negotiation_current_rates(n.id) cur ON cur.vendor_org_id = me
            LEFT JOIN negotiation_settings s ON s.org_id = n.org_id
            WHERE me = ANY (r.invited) AND n.status <> 'cancelled'
            ORDER BY r.started_at DESC;
        END $$;
        REVOKE ALL ON FUNCTION negotiation_requests_for_vendor() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION negotiation_requests_for_vendor() TO goxl_app;
"""


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE negotiation_settings
          ADD COLUMN vendor_sees varchar(20) NOT NULL DEFAULT 'rank'
            CHECK (vendor_sees IN ('rank', 'rank_and_lowest', 'nothing')),
          ADD COLUMN max_rounds integer NOT NULL DEFAULT 0 CHECK (max_rounds BETWEEN 0 AND 20),
          ADD COLUMN simple_skips_approvals boolean NOT NULL DEFAULT true,
          ADD COLUMN target_visible_to varchar(20) NOT NULL DEFAULT 'propose_or_run'
            CHECK (target_visible_to IN ('propose_or_run', 'run_only', 'all_viewers')),
          ADD COLUMN confirm_drop_bp integer NOT NULL DEFAULT 2000
            CHECK (confirm_drop_bp BETWEEN 0 AND 9000),
          ADD COLUMN tie_rule varchar(16) NOT NULL DEFAULT 'first_reached'
            CHECK (tie_rule IN ('first_reached', 'shared'));
        ALTER TABLE negotiation_rounds ADD COLUMN reminded_at timestamptz;
        DROP FUNCTION negotiation_requests_for_vendor();
        """
        + REQUESTS
    )


def downgrade() -> None:
    before = importlib.import_module(
        "app.modules.negotiation.migrations.0003_fair_ties_and_bid_trail"
    )
    op.execute(
        "DROP FUNCTION negotiation_requests_for_vendor();"
        + before._requests(before.RANK_AHEAD).replace("CREATE OR REPLACE", "CREATE")
        + """
        ALTER TABLE negotiation_rounds DROP COLUMN reminded_at;
        ALTER TABLE negotiation_settings DROP COLUMN vendor_sees, DROP COLUMN max_rounds,
          DROP COLUMN simple_skips_approvals, DROP COLUMN target_visible_to,
          DROP COLUMN confirm_drop_bp, DROP COLUMN tie_rule;
        """
    )
