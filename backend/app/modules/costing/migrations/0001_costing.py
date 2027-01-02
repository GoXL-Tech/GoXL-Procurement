"""costing: a project's BOQ kept for good, its costs, rules and revisions

A BOQ is read into `costing_drafts`, checked by a person and then becomes a project: its lines
go to `costing_lines`, what must be bought goes to `costing_items` with the most that may be
paid for each, and the project itself is made by `capex`. Money is whole paise; percentages a
person types (overhead, margin) are kept as they typed them.

Revision ID: cst_0001
Revises:
Create Date: 2027-01-02
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "cst_0001"
down_revision = None
branch_labels = ("costing",)
depends_on = ("org_0001", "prj_0001", "cpx_0001")

TABLES = {
    "costing_drafts": ["SELECT", "INSERT", "UPDATE", "DELETE"],
    "costing_boqs": ["SELECT", "INSERT", "UPDATE"],
    "costing_lines": ["SELECT", "INSERT", "UPDATE"],
    "costing_items": ["SELECT", "INSERT", "UPDATE"],
    "costing_norms": ["SELECT", "INSERT", "UPDATE", "DELETE"],
    "costing_rules": ["SELECT", "INSERT", "UPDATE", "DELETE"],
    "costing_rule_comments": ["SELECT", "INSERT", "DELETE"],
    "costing_revisions": ["SELECT", "INSERT", "UPDATE"],
}


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE costing_drafts (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          filename varchar(255) NOT NULL,
          document_id uuid,
          document_type varchar(80) NOT NULL,
          lines jsonb NOT NULL,
          checks jsonb NOT NULL DEFAULT '[]',
          terms jsonb NOT NULL DEFAULT '[]',
          sheets jsonb NOT NULL DEFAULT '[]',
          overhead_percent numeric(6, 2) NOT NULL DEFAULT 5,
          establishment_percent numeric(6, 2) NOT NULL DEFAULT 8,
          margin_percent numeric(6, 2) NOT NULL DEFAULT 15,
          project_id uuid REFERENCES projects (id),
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_costing_drafts_open ON costing_drafts (org_id, updated_at DESC)
          WHERE project_id IS NULL;

        CREATE TABLE costing_boqs (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          project_id uuid NOT NULL REFERENCES projects (id),
          draft_id uuid NOT NULL REFERENCES costing_drafts (id),
          filename varchar(255) NOT NULL,
          document_type varchar(80) NOT NULL,
          checks jsonb NOT NULL DEFAULT '[]',
          terms jsonb NOT NULL DEFAULT '[]',
          overhead_percent numeric(6, 2) NOT NULL
            CONSTRAINT ck_costing_overhead CHECK (overhead_percent BETWEEN 0 AND 100),
          establishment_percent numeric(6, 2) NOT NULL
            CONSTRAINT ck_costing_establishment CHECK (establishment_percent BETWEEN 0 AND 100),
          margin_percent numeric(6, 2) NOT NULL
            CONSTRAINT ck_costing_margin CHECK (margin_percent BETWEEN 0 AND 500),
          staff jsonb NOT NULL DEFAULT '[]',
          establishment jsonb NOT NULL DEFAULT '[]',
          staff_spent_paise bigint NOT NULL DEFAULT 0 CHECK (staff_spent_paise >= 0),
          establishment_spent_paise bigint NOT NULL DEFAULT 0
            CHECK (establishment_spent_paise >= 0),
          base_rates jsonb NOT NULL DEFAULT '{}',
          contract jsonb NOT NULL DEFAULT '{}',
          months integer NOT NULL CHECK (months BETWEEN 1 AND 240),
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_costing_boqs_project UNIQUE (org_id, project_id)
        );

        CREATE TABLE costing_lines (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          project_id uuid NOT NULL REFERENCES projects (id),
          position integer NOT NULL,
          sheet varchar(120) NOT NULL DEFAULT '',
          code varchar(60) NOT NULL,
          section varchar(300) NOT NULL DEFAULT '',
          parent text NOT NULL DEFAULT '',
          name text NOT NULL,
          description text NOT NULL,
          unit varchar(24) NOT NULL,
          quantity numeric(18, 3) NOT NULL CHECK (quantity >= 0),
          rate_paise bigint NOT NULL DEFAULT 0 CHECK (rate_paise >= 0),
          line_type varchar(4) NOT NULL
            CONSTRAINT ck_costing_lines_type CHECK (line_type IN ('sl', 'lab', 'sup', 'b2b')),
          trade varchar(20) NOT NULL,
          free_issue boolean NOT NULL DEFAULT false,
          rate_only boolean NOT NULL DEFAULT false,
          included boolean NOT NULL DEFAULT true,
          makes jsonb NOT NULL DEFAULT '[]',
          flags jsonb NOT NULL DEFAULT '[]',
          material_paise bigint CHECK (material_paise >= 0),
          labour_paise bigint CHECK (labour_paise >= 0),
          cost_source varchar(40) NOT NULL DEFAULT '',
          consumables_paise bigint CHECK (consumables_paise >= 0),
          margin_percent numeric(6, 2) CHECK (margin_percent BETWEEN 0 AND 500),
          updated_by uuid,
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_costing_lines_position UNIQUE (project_id, position)
        );

        CREATE TABLE costing_items (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          project_id uuid NOT NULL REFERENCES projects (id),
          item_key varchar(300) NOT NULL,
          kind varchar(12) NOT NULL CONSTRAINT ck_costing_items_kind
            CHECK (kind IN ('material', 'consumable', 'labour', 'back_to_back')),
          code varchar(40) NOT NULL,
          description varchar(300) NOT NULL,
          unit varchar(24) NOT NULL,
          category varchar(100) NOT NULL,
          trade varchar(20) NOT NULL,
          quantity numeric(18, 3) NOT NULL CHECK (quantity >= 0),
          limit_rate_paise bigint NOT NULL CHECK (limit_rate_paise >= 0),
          line_ids uuid[] NOT NULL,
          makes jsonb NOT NULL DEFAULT '[]',
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_costing_items_key UNIQUE (project_id, item_key),
          CONSTRAINT uq_costing_items_code UNIQUE (project_id, code)
        );

        -- The standard norms live in code; a row here is a company's own figure for one of
        -- them (same code) or a norm it added (code U...).
        CREATE TABLE costing_norms (
          org_id uuid NOT NULL REFERENCES organisations (id),
          code varchar(12) NOT NULL,
          work varchar(100) NOT NULL,
          words varchar(300),
          unit varchar(24) NOT NULL,
          item varchar(120) NOT NULL,
          item_unit varchar(24) NOT NULL,
          per numeric(14, 4) NOT NULL CHECK (per >= 0),
          rate_paise bigint NOT NULL CHECK (rate_paise >= 0),
          kind varchar(12) NOT NULL CHECK (kind IN ('main', 'consumable')),
          source varchar(200) NOT NULL DEFAULT '',
          is_on boolean NOT NULL DEFAULT true,
          updated_by uuid NOT NULL,
          updated_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (org_id, code)
        );

        CREATE TABLE costing_rules (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          kind varchar(8) NOT NULL CONSTRAINT ck_costing_rules_kind
            CHECK (kind IN ('use', 'waste', 'price', 'vendor', 'note')),
          words varchar(300) NOT NULL CHECK (btrim(words) <> ''),
          unit varchar(24),
          item varchar(120),
          item_unit varchar(24),
          amount numeric(14, 4) CHECK (amount > 0),
          rate_paise bigint CHECK (rate_paise >= 0),
          vendor varchar(200),
          note varchar(500),
          status varchar(8) NOT NULL DEFAULT 'proposed' CONSTRAINT ck_costing_rules_status
            CHECK (status IN ('proposed', 'agreed', 'paused')),
          written_by uuid NOT NULL,
          written_at timestamptz NOT NULL DEFAULT now(),
          decided_by uuid,
          decided_at timestamptz
        );

        CREATE TABLE costing_rule_comments (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          rule_id uuid NOT NULL REFERENCES costing_rules (id) ON DELETE CASCADE,
          body varchar(1000) NOT NULL CHECK (btrim(body) <> ''),
          said_by uuid NOT NULL,
          said_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_costing_rule_comments ON costing_rule_comments (rule_id, said_at);

        CREATE TABLE costing_revisions (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          project_id uuid NOT NULL REFERENCES projects (id),
          kind varchar(8) NOT NULL CHECK (kind IN ('revision', 'extra')),
          name varchar(255) NOT NULL,
          document_id uuid,
          changes jsonb NOT NULL,
          impact_paise bigint NOT NULL,
          status varchar(8) NOT NULL DEFAULT 'waiting' CONSTRAINT ck_costing_revisions_status
            CHECK (status IN ('waiting', 'approved', 'rejected')),
          raised_by uuid NOT NULL,
          raised_at timestamptz NOT NULL DEFAULT now(),
          decided_by uuid,
          decided_at timestamptz,
          reason varchar(500),
          CONSTRAINT ck_costing_revisions_decided
            CHECK ((status = 'waiting') = (decided_at IS NULL))
        );
        CREATE INDEX ix_costing_revisions ON costing_revisions (project_id, raised_at DESC);
        """
    )
    for table, rights in TABLES.items():
        op.execute(enable_rls(table, {f"{table}_tenant": ("ALL", TENANT)}))
        op.execute(grant_app(table, rights))


def downgrade() -> None:
    op.execute(f"DROP TABLE {', '.join(reversed(TABLES))};")
