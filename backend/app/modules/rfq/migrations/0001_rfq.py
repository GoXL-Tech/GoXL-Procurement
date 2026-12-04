"""rfq: asking approved vendors for a rate

One RFQ comes from one approved requisition, as the screen's "pick a requisition" says
(JM p.23-25, screenshots 13 and 13a). What the requisition asked for is **copied onto the
RFQ** when it is created: a vendor quotes against what it was sent, and a later change to
the requisition must not silently change what was asked.

The founder's release rule is the reason `status` has two live values before `open`: a
Procurement Manager releases at once, an Officer's RFQ waits as `pending_release` for a
Manager to approve. Nothing reaches a vendor until it is `open`.

Revision ID: rfq_0001
Revises:
Create Date: 2026-12-04
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "rfq_0001"
down_revision = None
branch_labels = ("rfq",)
depends_on = ("org_0001", "idn_0001", "prj_0001", "req_0001", "ven_0001")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE rfqs (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          number varchar(32) NOT NULL,
          requisition_id uuid NOT NULL REFERENCES requisitions (id),
          project_id uuid NOT NULL REFERENCES projects (id),
          -- copied from the requisition when the RFQ is made
          description varchar(300) NOT NULL,
          uom varchar(16) NOT NULL,
          quantity numeric(18, 3) NOT NULL
            CONSTRAINT ck_rfqs_quantity CHECK (quantity > 0),
          category varchar(100),
          required_by date NOT NULL,
          status varchar(16) NOT NULL DEFAULT 'draft'
            CONSTRAINT ck_rfqs_status
            CHECK (status IN ('draft', 'pending_release', 'open', 'closed', 'cancelled')),
          quotation_deadline date,
          send_via varchar(16) NOT NULL DEFAULT 'portal'
            CONSTRAINT ck_rfqs_send_via CHECK (send_via IN ('portal', 'email', 'both')),
          commercial_terms text,
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          released_by uuid,
          released_at timestamptz,
          closed_at timestamptz,
          close_reason varchar(500),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_rfqs_number UNIQUE (org_id, number),
          -- one live RFQ per requisition; a closed or cancelled one may be replaced
          CONSTRAINT ck_rfqs_deadline
            CHECK (status <> 'open' OR quotation_deadline IS NOT NULL)
        );
        CREATE INDEX ix_rfqs_project ON rfqs (project_id, status);
        CREATE UNIQUE INDEX uq_rfqs_live_per_requisition ON rfqs (requisition_id)
          WHERE status IN ('draft', 'pending_release', 'open');

        CREATE TABLE rfq_vendors (
          rfq_id uuid NOT NULL REFERENCES rfqs (id) ON DELETE CASCADE,
          org_id uuid NOT NULL REFERENCES organisations (id),
          vendor_org_id uuid NOT NULL REFERENCES organisations (id),
          invited_at timestamptz,
          reminded_at timestamptz,
          added_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (rfq_id, vendor_org_id)
        );
        CREATE INDEX ix_rfq_vendors_vendor ON rfq_vendors (vendor_org_id);

        CREATE FUNCTION rfq_next_number(p_org uuid, p_year integer)
        RETURNS text LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = public, pg_temp AS $$
        DECLARE n integer; prefix text;
        BEGIN
          prefix := 'RFQ-' || p_year::text;
          PERFORM pg_advisory_xact_lock(hashtext('rfq:' || p_org::text));
          SELECT count(*) + 1 INTO n FROM rfqs
            WHERE org_id = p_org AND number LIKE prefix || '-%';
          RETURN prefix || '-' || lpad(n::text, 4, '0');
        END $$;
        """
    )
    for table in ("rfqs", "rfq_vendors"):
        op.execute(enable_rls(table, {f"{table}_tenant": ("ALL", TENANT)}))
        op.execute(grant_app(table, ["SELECT", "INSERT", "UPDATE", "DELETE"]))
    op.execute("REVOKE ALL ON FUNCTION rfq_next_number(uuid, integer) FROM PUBLIC;")
    op.execute("GRANT EXECUTE ON FUNCTION rfq_next_number(uuid, integer) TO goxl_app;")


def downgrade() -> None:
    op.execute("DROP FUNCTION rfq_next_number(uuid, integer)")
    op.execute("DROP TABLE rfq_vendors, rfqs")
