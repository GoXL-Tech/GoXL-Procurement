"""negotiation: Negotiation & Reverse Auction (screen 16)

Sources: screen-specifications.md section 16, business rules BR-304 and BR-309 to BR-314,
role-screen-access.md (rows "Negotiation & Auction", "Propose a negotiation", "Technical OK
for negotiation", "Procurement OK for negotiation", "Run a negotiation / auction") and the
reference prototype's `p-negotiation`, `startRound`, `liveAuction` and the vendor's
"Submit revised rate".

- negotiations: one per RFQ. The shortlist is proposed, then approved by Engineering and
  by Procurement (BR-310; skipped on the Simple rule preset, as in the prototype), then
  rounds are run, then the result is finalised (vendor, final rate, remarks).
- negotiation_vendors: the shortlist, each with the first offer copied from its quote
  (rate, freight, other charges, quantity), so every later rate is costed the same way.
- negotiation_rounds: a sealed re-quote or a reverse auction; one open at a time (BR-312).
  `target_note` is the internal target: never returned to a vendor (BR-311).
- negotiation_bids: every revised rate, append-only. The landed rate is worked out here,
  in the database, from the vendor's first-offer charges: a vendor cannot send its own.
- negotiation_settings: the company's minimum drop per bid and the last-minute extension
  (defaults 0 and off, as in the prototype; the founder questions in negotiation.md).

`org_id` is always the buying company. A vendor reaches its own requests and places a bid
only through the two SECURITY DEFINER functions below, which refuse any context that is not
a vendor and narrow to that vendor themselves. Forced RLS on org_id everywhere.

Revision ID: neg_0001
Revises:
Create Date: 2026-12-25
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "neg_0001"
down_revision = None
branch_labels = ("negotiation",)
depends_on = ("rfq_0001",)

KIND = "coalesce(current_setting('app.org_kind', true), '')"
TABLES = (
    "negotiations",
    "negotiation_vendors",
    "negotiation_rounds",
    "negotiation_bids",
    "negotiation_settings",
)


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE negotiations (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          rfq_id uuid NOT NULL REFERENCES rfqs (id),
          rfq_number varchar(40) NOT NULL,
          description varchar(500) NOT NULL,
          uom varchar(16) NOT NULL,
          quantity numeric(18, 3) NOT NULL CHECK (quantity > 0),
          status varchar(20) NOT NULL
            CHECK (status IN ('shortlist_pending', 'open', 'finalised', 'cancelled')),
          proposed_by uuid NOT NULL,
          proposed_at timestamptz NOT NULL DEFAULT now(),
          approvals_skipped boolean NOT NULL DEFAULT false,
          technical_ok_by uuid,
          technical_ok_at timestamptz,
          commercial_ok_by uuid,
          commercial_ok_at timestamptz,
          final_vendor_org_id uuid REFERENCES organisations (id),
          final_basic_rate_paise bigint CHECK (final_basic_rate_paise > 0),
          final_landed_rate_paise bigint CHECK (final_landed_rate_paise > 0),
          remarks varchar(1000),
          finalised_by uuid,
          finalised_at timestamptz,
          cancel_reason varchar(500),
          cancelled_by uuid,
          cancelled_at timestamptz
        );
        -- one live negotiation per RFQ; a cancelled one may be followed by a new one
        CREATE UNIQUE INDEX uq_negotiations_live ON negotiations (rfq_id)
          WHERE status <> 'cancelled';
        CREATE INDEX ix_negotiations_status ON negotiations (org_id, status);

        CREATE TABLE negotiation_vendors (
          negotiation_id uuid NOT NULL REFERENCES negotiations (id),
          org_id uuid NOT NULL REFERENCES organisations (id),
          vendor_org_id uuid NOT NULL REFERENCES organisations (id),
          quotation_id uuid NOT NULL,
          first_basic_rate_paise bigint NOT NULL CHECK (first_basic_rate_paise > 0),
          first_landed_rate_paise bigint NOT NULL CHECK (first_landed_rate_paise > 0),
          freight_paise bigint NOT NULL CHECK (freight_paise >= 0),
          other_charges_paise bigint NOT NULL CHECK (other_charges_paise >= 0),
          quantity numeric(18, 3) NOT NULL CHECK (quantity > 0),
          PRIMARY KEY (negotiation_id, vendor_org_id)
        );
        CREATE INDEX ix_negotiation_vendors_vendor ON negotiation_vendors (vendor_org_id);

        CREATE TABLE negotiation_rounds (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          negotiation_id uuid NOT NULL REFERENCES negotiations (id),
          round_no integer NOT NULL CHECK (round_no >= 1),
          kind varchar(10) NOT NULL CHECK (kind IN ('sealed', 'auction')),
          invited uuid[] NOT NULL CHECK (cardinality(invited) >= 2),
          deadline_at timestamptz NOT NULL,
          target_note varchar(1000),
          started_by uuid NOT NULL,
          started_at timestamptz NOT NULL DEFAULT now(),
          closed_at timestamptz,
          closed_by uuid,
          CONSTRAINT uq_negotiation_rounds_no UNIQUE (negotiation_id, round_no)
        );
        -- BR-312: one round at a time
        CREATE UNIQUE INDEX uq_negotiation_rounds_open ON negotiation_rounds (negotiation_id)
          WHERE closed_at IS NULL;

        CREATE TABLE negotiation_bids (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          round_id uuid NOT NULL REFERENCES negotiation_rounds (id),
          negotiation_id uuid NOT NULL REFERENCES negotiations (id),
          vendor_org_id uuid NOT NULL REFERENCES organisations (id),
          basic_rate_paise bigint NOT NULL CHECK (basic_rate_paise > 0),
          landed_rate_paise bigint NOT NULL CHECK (landed_rate_paise > 0),
          remarks varchar(500),
          submitted_at timestamptz NOT NULL DEFAULT clock_timestamp()
        );
        CREATE INDEX ix_negotiation_bids_round ON negotiation_bids (round_id, vendor_org_id);
        CREATE TRIGGER negotiation_bids_append_only
          BEFORE UPDATE OR DELETE ON negotiation_bids
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();

        CREATE TABLE negotiation_settings (
          org_id uuid PRIMARY KEY REFERENCES organisations (id),
          min_drop_bp integer NOT NULL DEFAULT 0 CHECK (min_drop_bp BETWEEN 0 AND 5000),
          extend_minutes integer NOT NULL DEFAULT 0 CHECK (extend_minutes BETWEEN 0 AND 60),
          extend_window_minutes integer NOT NULL DEFAULT 0
            CHECK (extend_window_minutes BETWEEN 0 AND 60),
          updated_by uuid NOT NULL,
          updated_at timestamptz NOT NULL DEFAULT now()
        );
        """
    )
    for table in TABLES:
        op.execute(enable_rls(table, {f"{table}_tenant": ("ALL", TENANT)}))
        op.execute(grant_app(table, ["SELECT", "INSERT", "UPDATE"]))

    # The vendor's current offer: its latest bid in any round of the negotiation, or its
    # first offer when it has not bid. Used by both functions below.
    op.execute(
        """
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
    )

    # What a vendor sees: every round it was invited to, with its own current offer and, in
    # an auction, its own rank among the invited vendors - never another vendor's rate and
    # never the internal target (BR-311).
    op.execute(
        f"""
        CREATE FUNCTION negotiation_requests_for_vendor()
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
                       AND o.landed_rate_paise < cur.landed_rate_paise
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
    )

    # A revised rate. Everything is checked here, inside the buying company's records:
    # invited, the round still open and before its deadline, lower than the vendor's own
    # current offer by at least the company's minimum drop. The landed rate is costed from
    # the vendor's first-offer charges (basic x quantity + freight + other, / quantity,
    # nearest paisa). A bid in the last minutes extends the deadline when the company
    # has switched that on. Returns the error text, or NULL when the bid was taken.
    op.execute(
        f"""
        CREATE FUNCTION negotiation_bid_submit(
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
        REVOKE ALL ON FUNCTION negotiation_bid_submit(uuid, uuid, bigint, text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION negotiation_bid_submit(uuid, uuid, bigint, text) TO goxl_app;
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP FUNCTION negotiation_bid_submit(uuid, uuid, bigint, text);"
        " DROP FUNCTION negotiation_requests_for_vendor();"
        " DROP FUNCTION negotiation_current_rates(uuid);"
        " DROP TABLE negotiation_bids, negotiation_rounds, negotiation_vendors,"
        " negotiation_settings, negotiations;"
    )
