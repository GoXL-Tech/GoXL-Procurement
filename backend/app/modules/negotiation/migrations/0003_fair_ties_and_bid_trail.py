"""negotiation: fair ties, exact times, and every bid in the audit trail

QA of 2 Jan 2027 (the smaller problems):

- **Ties.** Two vendors at the same landed rate both showed "L1". Now the one that
  reached that rate first ranks higher; two vendors still on their first offers at the
  same rate share the rank (nothing tells them apart). `negotiation_current_rates` now
  also returns `reached_at`, the time of the vendor's latest bid (NULL on its first offer).
- **Exact times.** A bid was checked against the deadline at the time its transaction
  began (`now()`), so a bid that waited for a moment behind another one could be taken
  just after the deadline. The check, the stamp and the extension now use the real clock
  (`clock_timestamp()`).
- **Extensions are kept.** Before, a last-minute extension simply overwrote the deadline
  and the old one was lost. Each one is now a row of `negotiation_round_extensions`
  (append-only): the bid that caused it, the old and the new deadline. The service then
  writes every bid and extension to the buying company's audit log through `audit`'s
  public `record`, in that company's context (this module touches only its own tables).

Revision ID: neg_0003
Revises: neg_0002
Create Date: 2027-01-02
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "neg_0003"
down_revision = "neg_0002"
branch_labels = None
depends_on = None

KIND = "coalesce(current_setting('app.org_kind', true), '')"

CURRENT_RATES = """
        CREATE FUNCTION negotiation_current_rates(p_negotiation uuid)
        RETURNS TABLE (vendor_org_id uuid, basic_rate_paise bigint, landed_rate_paise bigint,
                       reached_at timestamptz)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
          SELECT v.vendor_org_id,
                 coalesce(b.basic_rate_paise, v.first_basic_rate_paise),
                 coalesce(b.landed_rate_paise, v.first_landed_rate_paise),
                 b.submitted_at
          FROM negotiation_vendors v
          LEFT JOIN LATERAL (
            SELECT x.basic_rate_paise, x.landed_rate_paise, x.submitted_at
            FROM negotiation_bids x
            WHERE x.negotiation_id = v.negotiation_id AND x.vendor_org_id = v.vendor_org_id
            ORDER BY x.submitted_at DESC, x.id DESC LIMIT 1
          ) b ON true
          WHERE v.negotiation_id = p_negotiation
        $$;
        REVOKE ALL ON FUNCTION negotiation_current_rates(uuid) FROM PUBLIC;
"""

OLD_CURRENT_RATES = """
        CREATE FUNCTION negotiation_current_rates(p_negotiation uuid)
        RETURNS TABLE (vendor_org_id uuid, basic_rate_paise bigint, landed_rate_paise bigint)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
          SELECT v.vendor_org_id,
                 coalesce(b.basic_rate_paise, v.first_basic_rate_paise),
                 coalesce(b.landed_rate_paise, v.first_landed_rate_paise)
          FROM negotiation_vendors v
          LEFT JOIN LATERAL (
            SELECT x.basic_rate_paise, x.landed_rate_paise FROM negotiation_bids x
            WHERE x.negotiation_id = v.negotiation_id AND x.vendor_org_id = v.vendor_org_id
            ORDER BY x.submitted_at DESC, x.id DESC LIMIT 1
          ) b ON true
          WHERE v.negotiation_id = p_negotiation
        $$;
        REVOKE ALL ON FUNCTION negotiation_current_rates(uuid) FROM PUBLIC;
"""


def _requests(rank_ahead: str) -> str:
    return f"""
        CREATE OR REPLACE FUNCTION negotiation_requests_for_vendor()
        RETURNS TABLE (round_id uuid, negotiation_id uuid, company_org_id uuid,
                       rfq_id uuid, rfq_number text, description text, uom text,
                       quantity numeric, round_no integer, kind text,
                       deadline_at timestamptz, open boolean, invited_count integer,
                       first_basic_rate_paise bigint, current_basic_rate_paise bigint,
                       current_landed_rate_paise bigint, my_rank integer,
                       bids_in_round integer)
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
                   CASE WHEN r.kind = 'auction' THEN (
                     SELECT 1 + count(*)::integer
                     FROM negotiation_current_rates(n.id) o
                     WHERE o.vendor_org_id = ANY (r.invited)
                       AND o.vendor_org_id <> me
                       AND ({rank_ahead})
                   ) END,
                   (SELECT count(*)::integer FROM negotiation_bids b
                    WHERE b.round_id = r.id AND b.vendor_org_id = me)
            FROM negotiation_rounds r
            JOIN negotiations n ON n.id = r.negotiation_id
            JOIN negotiation_vendors v ON v.negotiation_id = n.id AND v.vendor_org_id = me
            JOIN negotiation_current_rates(n.id) cur ON cur.vendor_org_id = me
            WHERE me = ANY (r.invited) AND n.status <> 'cancelled'
            ORDER BY r.started_at DESC;
        END $$;
        REVOKE ALL ON FUNCTION negotiation_requests_for_vendor() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION negotiation_requests_for_vendor() TO goxl_app;
"""


# Another vendor is ahead: lower landed rate, or the same one reached earlier. A first
# offer counts as reached before any bid ('-infinity'), so two first offers tie.
RANK_AHEAD = (
    "o.landed_rate_paise < cur.landed_rate_paise"
    " OR (o.landed_rate_paise = cur.landed_rate_paise"
    " AND coalesce(o.reached_at, '-infinity') < coalesce(cur.reached_at, '-infinity'))"
)
OLD_RANK_AHEAD = "o.landed_rate_paise < cur.landed_rate_paise"


def _bid_submit(now: str, extend_to: str, trail: bool) -> str:
    audit_extend = (
        """
              INSERT INTO negotiation_round_extensions (bid_id, org_id, round_id,
                negotiation_id, from_deadline, to_deadline, extended_at)
              VALUES (p_id, n.org_id, r.id, n.id, r.deadline_at, new_deadline, at);"""
        if trail
        else ""
    )
    return f"""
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
          at timestamptz;
          new_deadline timestamptz;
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
          at := {now};  -- after the lock: the moment the bid is really taken
          SELECT * INTO n FROM negotiations WHERE id = r.negotiation_id;
          IF n.status <> 'open' OR r.closed_at IS NOT NULL OR r.deadline_at <= at THEN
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
                                        basic_rate_paise, landed_rate_paise, remarks,
                                        submitted_at)
          VALUES (p_id, n.org_id, r.id, n.id, me, p_rate, landed, p_remarks, at);
          IF s.org_id IS NOT NULL AND s.extend_minutes > 0
             AND r.deadline_at - at < make_interval(mins => s.extend_window_minutes) THEN
            new_deadline := {extend_to};
            IF new_deadline > r.deadline_at THEN
              UPDATE negotiation_rounds SET deadline_at = new_deadline WHERE id = r.id;{audit_extend}
            END IF;
          END IF;
          RETURN NULL;
        END $$;
"""


EXTENSIONS = """
        CREATE TABLE negotiation_round_extensions (
          bid_id uuid PRIMARY KEY REFERENCES negotiation_bids (id),
          org_id uuid NOT NULL REFERENCES organisations (id),
          round_id uuid NOT NULL REFERENCES negotiation_rounds (id),
          negotiation_id uuid NOT NULL REFERENCES negotiations (id),
          from_deadline timestamptz NOT NULL,
          to_deadline timestamptz NOT NULL CHECK (to_deadline > from_deadline),
          extended_at timestamptz NOT NULL
        );
        CREATE INDEX ix_negotiation_round_extensions_round
          ON negotiation_round_extensions (round_id);
        CREATE TRIGGER negotiation_round_extensions_append_only
          BEFORE UPDATE OR DELETE ON negotiation_round_extensions
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();
"""


def upgrade() -> None:
    op.execute(EXTENSIONS)
    op.execute(
        enable_rls(
            "negotiation_round_extensions",
            {"negotiation_round_extensions_tenant": ("ALL", TENANT)},
        )
    )
    # Written only by negotiation_bid_submit (SECURITY DEFINER); the company reads it.
    op.execute(grant_app("negotiation_round_extensions", ["SELECT"]))
    op.execute(
        "DROP FUNCTION negotiation_current_rates(uuid);"
        + CURRENT_RATES
        + _requests(RANK_AHEAD)
        + _bid_submit(
            "clock_timestamp()",
            "greatest(r.deadline_at, at + make_interval(mins => s.extend_minutes))",
            trail=True,
        )
    )


def downgrade() -> None:
    op.execute(
        "DROP TABLE negotiation_round_extensions;"
        " DROP FUNCTION negotiation_current_rates(uuid);"
        + OLD_CURRENT_RATES
        + _requests(OLD_RANK_AHEAD)
        + _bid_submit(
            "now()",
            "greatest(r.deadline_at, now() + make_interval(mins => s.extend_minutes))",
            trail=False,
        )
    )
