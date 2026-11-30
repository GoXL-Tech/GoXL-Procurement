"""projects: the project, its departments and who is on its team

A project is the spine of the buying flow: requisitions, CAPEX, RFQs, orders and reports
all hang off one. Three tables only — the setup wizard, the BOQ and the CAPEX plan belong
to `capex`, and stock and sites to the modules that own them.

- Forced RLS on org_id everywhere: a company sees only its own projects.
- `code` is unique per company, not globally: two companies may both have "EPC-001".
- Department CAPEX shares are basis points (10000 = 100%), so a share like 12.5% is exact
  and the "must total 100%" rule is integer arithmetic, never a float comparison. The
  whole set of a project is written at once, so it is never half-valid.
- A person may hold more than one role on a project (primary key includes the role).
- `created_by` and `assigned_by` record who acted and carry no foreign key, as everywhere
  else in this codebase: the record must outlive the person. A *membership* does have one
  (`project_members.user_id`, cascading), because a person who is gone is not on a team.

Revision ID: prj_0001
Revises:
Create Date: 2026-11-30
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "prj_0001"
down_revision = None
branch_labels = ("projects",)
depends_on = ("org_0001", "idn_0001", "acc_0001")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE projects (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          code varchar(32) NOT NULL,
          name varchar(200) NOT NULL,
          business_model varchar(32) NOT NULL
            CONSTRAINT ck_projects_business_model
            CHECK (business_model IN ('epc', 'civil_infrastructure',
                                      'manufacturing_capex', 'other')),
          client varchar(200),
          contract_value_paise bigint
            CONSTRAINT ck_projects_value CHECK (contract_value_paise >= 0),
          duration_months integer
            CONSTRAINT ck_projects_duration CHECK (duration_months > 0),
          start_date date,
          state varchar(100),
          location varchar(255),
          status varchar(16) NOT NULL DEFAULT 'draft'
            CONSTRAINT ck_projects_status
            CHECK (status IN ('draft', 'active', 'on_hold', 'closed')),
          created_at timestamptz NOT NULL DEFAULT now(),
          created_by uuid,
          closed_at timestamptz,
          CONSTRAINT uq_projects_code UNIQUE (org_id, code)
        );

        CREATE TABLE project_departments (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          project_id uuid NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
          name varchar(100) NOT NULL,
          head_user_id uuid REFERENCES users (id) ON DELETE SET NULL,
          capex_share_bp integer NOT NULL DEFAULT 0
            CONSTRAINT ck_project_departments_share
            CHECK (capex_share_bp BETWEEN 0 AND 10000),
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_project_departments_name UNIQUE (project_id, name)
        );
        CREATE INDEX ix_project_departments_project ON project_departments (project_id);

        CREATE TABLE project_members (
          org_id uuid NOT NULL REFERENCES organisations (id),
          project_id uuid NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
          user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
          project_role varchar(32) NOT NULL,
          assigned_at timestamptz NOT NULL DEFAULT now(),
          assigned_by uuid,
          PRIMARY KEY (project_id, user_id, project_role)
        );
        CREATE INDEX ix_project_members_user ON project_members (user_id);
        """
    )
    op.execute(
        enable_rls(
            "projects",
            {
                "projects_tenant_select": ("SELECT", TENANT),
                "projects_tenant_insert": ("INSERT", TENANT),
                "projects_tenant_update": ("UPDATE", TENANT),
            },
        )
    )
    op.execute(
        enable_rls(
            "project_departments",
            {"project_departments_tenant": ("ALL", TENANT)},
        )
    )
    op.execute(
        enable_rls(
            "project_members",
            {"project_members_tenant": ("ALL", TENANT)},
        )
    )
    op.execute(grant_app("projects", ["SELECT", "INSERT", "UPDATE"]))
    op.execute(grant_app("project_departments", ["SELECT", "INSERT", "UPDATE", "DELETE"]))
    op.execute(grant_app("project_members", ["SELECT", "INSERT", "DELETE"]))


def downgrade() -> None:
    op.execute("DROP TABLE project_members")
    op.execute("DROP TABLE project_departments")
    op.execute("DROP TABLE projects")
