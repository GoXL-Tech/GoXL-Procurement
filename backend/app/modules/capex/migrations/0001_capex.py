"""capex: the project and CAPEX setup wizard

Four steps (JM p.14-17, screenshots 07a-07d) that end in one atomic act: the project, its
departments, its CAPEX plan and each department's allocation are created together or not
at all. A half-created project with no budget is not a state anyone should have to clean up.

- `capex_setup_drafts` is the wizard's working state, which is why almost every column is
  nullable: a draft is unfinished by definition. `project_id` stays empty until step 4
  succeeds, and that is what "this draft has been used" means.
- `capex_boq_lines` holds what the bill of quantities says. The **quantity formulator** of
  step 3 is stored as it was typed - driver quantity, factor, waste - so the number can be
  explained later, and `quantity` is the result.
- Money is whole paise, rounded by one documented rule (`money.py`, BRG-Q2). A line's
  value is stored, not recomputed on the fly, so the plan that was approved stays the plan.

Revision ID: cpx_0001
Revises:
Create Date: 2026-12-04
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "cpx_0001"
down_revision = None
branch_labels = ("capex",)
depends_on = ("org_0001", "idn_0001", "prj_0001")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE capex_setup_drafts (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          business_model varchar(32)
            CONSTRAINT ck_capex_drafts_model
            CHECK (business_model IS NULL OR business_model IN
                   ('epc', 'civil_infrastructure', 'manufacturing_capex', 'other')),
          code varchar(32),
          name varchar(200),
          client varchar(200),
          contract_value_paise bigint
            CONSTRAINT ck_capex_drafts_value CHECK (contract_value_paise >= 0),
          duration_months integer
            CONSTRAINT ck_capex_drafts_duration CHECK (duration_months > 0),
          start_date date,
          state varchar(100),
          location varchar(255),
          target_saving_bp integer NOT NULL DEFAULT 0
            CONSTRAINT ck_capex_drafts_saving CHECK (target_saving_bp BETWEEN 0 AND 10000),
          departments jsonb NOT NULL DEFAULT '[]'::jsonb,
          project_id uuid REFERENCES projects (id),
          created_by uuid,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_capex_drafts_open ON capex_setup_drafts (org_id)
          WHERE project_id IS NULL;

        CREATE TABLE capex_boq_lines (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          draft_id uuid NOT NULL REFERENCES capex_setup_drafts (id) ON DELETE CASCADE,
          position integer NOT NULL DEFAULT 0,
          item_code varchar(40),
          description varchar(300) NOT NULL
            CONSTRAINT ck_capex_lines_description CHECK (btrim(description) <> ''),
          line_type varchar(8) NOT NULL DEFAULT 'material'
            CONSTRAINT ck_capex_lines_type CHECK (line_type IN ('material', 'service')),
          uom varchar(16) NOT NULL,
          category varchar(100),
          department varchar(100),
          -- the quantity formulator, kept so the number can be explained
          driver_qty numeric(18, 3),
          factor numeric(12, 4),
          waste_bp integer NOT NULL DEFAULT 0
            CONSTRAINT ck_capex_lines_waste CHECK (waste_bp BETWEEN 0 AND 10000),
          quantity numeric(18, 3) NOT NULL
            CONSTRAINT ck_capex_lines_quantity CHECK (quantity > 0),
          tender_rate_paise bigint NOT NULL
            CONSTRAINT ck_capex_lines_rate CHECK (tender_rate_paise >= 0),
          value_paise bigint NOT NULL
            CONSTRAINT ck_capex_lines_value CHECK (value_paise >= 0),
          created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_capex_lines_draft ON capex_boq_lines (draft_id, position);

        CREATE TABLE capex_plans (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          project_id uuid NOT NULL REFERENCES projects (id),
          draft_id uuid REFERENCES capex_setup_drafts (id),
          tender_value_paise bigint NOT NULL
            CONSTRAINT ck_capex_plans_tender CHECK (tender_value_paise >= 0),
          target_saving_bp integer NOT NULL
            CONSTRAINT ck_capex_plans_saving CHECK (target_saving_bp BETWEEN 0 AND 10000),
          capex_budget_paise bigint NOT NULL
            CONSTRAINT ck_capex_plans_budget CHECK (capex_budget_paise >= 0),
          planned_saving_paise bigint NOT NULL
            CONSTRAINT ck_capex_plans_planned CHECK (planned_saving_paise >= 0),
          created_by uuid,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_capex_plans_project UNIQUE (project_id)
        );

        CREATE TABLE capex_allocations (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          plan_id uuid NOT NULL REFERENCES capex_plans (id) ON DELETE CASCADE,
          department_id uuid NOT NULL REFERENCES project_departments (id) ON DELETE CASCADE,
          share_bp integer NOT NULL
            CONSTRAINT ck_capex_allocations_share CHECK (share_bp BETWEEN 0 AND 10000),
          amount_paise bigint NOT NULL
            CONSTRAINT ck_capex_allocations_amount CHECK (amount_paise >= 0),
          CONSTRAINT uq_capex_allocations UNIQUE (plan_id, department_id)
        );
        CREATE INDEX ix_capex_allocations_department
          ON capex_allocations (department_id);
        """
    )
    for table in ("capex_setup_drafts", "capex_boq_lines", "capex_plans", "capex_allocations"):
        op.execute(enable_rls(table, {f"{table}_tenant": ("ALL", TENANT)}))
        op.execute(grant_app(table, ["SELECT", "INSERT", "UPDATE", "DELETE"]))


def downgrade() -> None:
    op.execute("DROP TABLE capex_allocations, capex_plans, capex_boq_lines, capex_setup_drafts")
