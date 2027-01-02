"""schedule: a project's activities, the baseline they are measured against, its documents

Days are counted from the schedule's start date, so that moving the start moves everything.
The baseline is kept on each activity: what was agreed, beside what is planned now.

Revision ID: sch_0001
Revises:
Create Date: 2027-01-02
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "sch_0001"
down_revision = None
branch_labels = ("schedule",)
depends_on = ("org_0001", "prj_0001", "cst_0001")

TABLES = {
    "schedules": ["SELECT", "INSERT", "UPDATE"],
    "schedule_activities": ["SELECT", "INSERT", "UPDATE", "DELETE"],
    "schedule_documents": ["SELECT", "INSERT", "UPDATE", "DELETE"],
}


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE schedules (
          project_id uuid PRIMARY KEY REFERENCES projects (id),
          org_id uuid NOT NULL REFERENCES organisations (id),
          start_date date NOT NULL,
          months integer NOT NULL CHECK (months BETWEEN 1 AND 120),
          baseline_at timestamptz,
          drafted_by uuid NOT NULL,
          drafted_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now()
        );

        CREATE TABLE schedule_activities (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          project_id uuid NOT NULL REFERENCES schedules (project_id),
          position integer NOT NULL,
          stage varchar(8) NOT NULL,
          name varchar(160) NOT NULL CHECK (btrim(name) <> ''),
          start_day integer NOT NULL CHECK (start_day >= 0),
          days integer NOT NULL CHECK (days BETWEEN 1 AND 5000),
          follows uuid REFERENCES schedule_activities (id) ON DELETE SET NULL,
          lag_days integer NOT NULL DEFAULT 0,
          lines jsonb NOT NULL DEFAULT '[]',
          gangs integer CHECK (gangs BETWEEN 0 AND 500),
          percent integer NOT NULL DEFAULT 0 CHECK (percent BETWEEN 0 AND 100),
          started_on date,
          milestone boolean NOT NULL DEFAULT false,
          base_start integer,
          base_days integer,
          CONSTRAINT ck_schedule_activities_base
            CHECK ((base_start IS NULL) = (base_days IS NULL))
        );
        CREATE INDEX ix_schedule_activities ON schedule_activities (project_id, position);

        CREATE TABLE schedule_documents (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          project_id uuid NOT NULL REFERENCES projects (id),
          document_id uuid NOT NULL,
          filename varchar(255) NOT NULL,
          base_name varchar(255) NOT NULL,
          kind varchar(16) NOT NULL CONSTRAINT ck_schedule_documents_kind CHECK (kind IN
            ('boq', 'tender', 'contract', 'drawing', 'specification', 'client_schedule', 'other')),
          revision integer NOT NULL CHECK (revision >= 0),
          read_note varchar(300) NOT NULL,
          limits jsonb NOT NULL DEFAULT '[]',
          months integer,
          added_by uuid NOT NULL,
          added_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_schedule_documents ON schedule_documents (project_id, added_at);
        """
    )
    for table, rights in TABLES.items():
        op.execute(enable_rls(table, {f"{table}_tenant": ("ALL", TENANT)}))
        op.execute(grant_app(table, rights))


def downgrade() -> None:
    op.execute(f"DROP TABLE {', '.join(reversed(TABLES))};")
