"""requisitions: a request to buy something for a project

One requisition is one item, as the reference screen's table is laid out (JM p.21-22,
screenshot 12: requisition, material/service, quantity, required by, priority, estimated
budget, status, department/store/raised by).

- `kind` is `material` (an item from Material Master, on a project line) or `small_store`
  (consumables, PPE, tools, stationery, which have no master record). Service requisitions
  are a later phase: they would make Service Master a hard dependency of this module, which
  is a licensing decision nobody has taken.
- Money is whole paise, like everywhere else. `estimated_value_paise` is what the approval
  engine bands on, so it is stored on the row that was approved and never recomputed.
- The approval itself lives in `workflow`; this module keeps only its own status and the
  id of the request it started, and never reads the engine's tables.
- `number` is the human-readable code (REQ-EPC-0039 in the reference). It is unique per
  company, not globally.

Revision ID: req_0001
Revises:
Create Date: 2026-12-04
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "req_0001"
down_revision = None
branch_labels = ("requisitions",)
depends_on = ("org_0001", "idn_0001", "prj_0001", "mat_0001")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE requisitions (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          number varchar(32) NOT NULL,
          project_id uuid NOT NULL REFERENCES projects (id),
          department_id uuid REFERENCES project_departments (id),
          kind varchar(16) NOT NULL
            CONSTRAINT ck_requisitions_kind CHECK (kind IN ('material', 'small_store')),
          item_id uuid,
          project_line_id uuid,
          description varchar(300) NOT NULL,
          uom varchar(16) NOT NULL,
          quantity numeric(18, 3) NOT NULL
            CONSTRAINT ck_requisitions_quantity CHECK (quantity > 0),
          required_by date NOT NULL,
          location varchar(160),
          priority varchar(10) NOT NULL DEFAULT 'normal'
            CONSTRAINT ck_requisitions_priority
            CHECK (priority IN ('critical', 'urgent', 'normal')),
          estimated_rate_paise bigint
            CONSTRAINT ck_requisitions_rate CHECK (estimated_rate_paise >= 0),
          estimated_value_paise bigint NOT NULL DEFAULT 0
            CONSTRAINT ck_requisitions_value CHECK (estimated_value_paise >= 0),
          specification text,
          remarks text,
          status varchar(16) NOT NULL DEFAULT 'draft'
            CONSTRAINT ck_requisitions_status
            CHECK (status IN ('draft', 'pending_approval', 'clarification',
                              'approved', 'rejected', 'withdrawn')),
          approval_request_id uuid,
          decided_at timestamptz,
          raised_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_requisitions_number UNIQUE (org_id, number)
        );
        CREATE INDEX ix_requisitions_project ON requisitions (project_id, status);
        CREATE INDEX ix_requisitions_raiser ON requisitions (raised_by);
        -- The relay delivers one approval decision per request; this is how the handler
        -- finds the requisition that started it.
        CREATE INDEX ix_requisitions_approval ON requisitions (approval_request_id)
          WHERE approval_request_id IS NOT NULL;

        -- Per-company numbering, taken inside the caller's transaction.
        CREATE FUNCTION requisitions_next_number(p_org uuid, p_prefix text)
        RETURNS text LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = public, pg_temp AS $$
        DECLARE n integer;
        BEGIN
          PERFORM pg_advisory_xact_lock(hashtext('req:' || p_org::text));
          SELECT count(*) + 1 INTO n FROM requisitions
            WHERE org_id = p_org AND number LIKE p_prefix || '-%';
          RETURN p_prefix || '-' || lpad(n::text, 4, '0');
        END $$;
        """
    )
    op.execute(
        enable_rls(
            "requisitions",
            {
                "requisitions_tenant_select": ("SELECT", TENANT),
                "requisitions_tenant_insert": ("INSERT", TENANT),
                "requisitions_tenant_update": ("UPDATE", TENANT),
            },
        )
    )
    op.execute(grant_app("requisitions", ["SELECT", "INSERT", "UPDATE"]))
    op.execute("REVOKE ALL ON FUNCTION requisitions_next_number(uuid, text) FROM PUBLIC;")
    op.execute("GRANT EXECUTE ON FUNCTION requisitions_next_number(uuid, text) TO goxl_app;")


def downgrade() -> None:
    op.execute("DROP FUNCTION requisitions_next_number(uuid, text)")
    op.execute("DROP TABLE requisitions")
