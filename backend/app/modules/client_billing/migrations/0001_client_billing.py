"""client_billing: work measured at site and the running bills sent to the client

Work is kept as the total quantity done to date for each BOQ line, which is how a site
measures it. A bill keeps its own copy of each line (words, rate and quantity), because a
later change of the BOQ must not rewrite a bill the client already holds.

Revision ID: cbl_0001
Revises:
Create Date: 2027-01-02
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "cbl_0001"
down_revision = None
branch_labels = ("client_billing",)
depends_on = ("org_0001", "prj_0001", "cst_0001")

TABLES = {
    "client_bill_work": ["SELECT", "INSERT", "UPDATE"],
    "client_bills": ["SELECT", "INSERT", "UPDATE", "DELETE"],
    "client_bill_lines": ["SELECT", "INSERT", "DELETE"],
}


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE client_bill_work (
          org_id uuid NOT NULL REFERENCES organisations (id),
          project_id uuid NOT NULL REFERENCES projects (id),
          line_id uuid NOT NULL,
          done numeric(15, 3) NOT NULL CHECK (done >= 0),
          updated_by uuid NOT NULL,
          updated_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (project_id, line_id)
        );

        CREATE TABLE client_bills (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          project_id uuid NOT NULL REFERENCES projects (id),
          number integer NOT NULL CHECK (number > 0),
          bill_number varchar(60),
          bill_date date NOT NULL,
          document_id uuid,
          filename varchar(255),
          value_paise bigint NOT NULL CHECK (value_paise > 0),
          retention_percent numeric(5, 2) NOT NULL CHECK (retention_percent BETWEEN 0 AND 100),
          to_check integer NOT NULL DEFAULT 0 CHECK (to_check >= 0),
          status varchar(9) NOT NULL DEFAULT 'submitted' CONSTRAINT ck_client_bills_status
            CHECK (status IN ('submitted', 'certified', 'paid')),
          certified_paise bigint CHECK (certified_paise >= 0),
          raised_by uuid NOT NULL,
          raised_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_client_bills_number UNIQUE (project_id, number),
          CONSTRAINT ck_client_bills_certified
            CHECK ((status = 'submitted') = (certified_paise IS NULL))
        );
        CREATE UNIQUE INDEX uq_client_bills_own_number
          ON client_bills (project_id, lower(bill_number));

        CREATE TABLE client_bill_lines (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          bill_id uuid NOT NULL REFERENCES client_bills (id) ON DELETE CASCADE,
          position integer NOT NULL,
          line_id uuid,
          code varchar(60) NOT NULL DEFAULT '',
          description varchar(2000) NOT NULL,
          unit varchar(24) NOT NULL DEFAULT '',
          quantity numeric(15, 3) NOT NULL,
          rate_paise bigint NOT NULL,
          value_paise bigint NOT NULL,
          checks jsonb NOT NULL DEFAULT '[]'
        );
        CREATE INDEX ix_client_bill_lines ON client_bill_lines (bill_id, position);
        CREATE INDEX ix_client_bill_lines_boq ON client_bill_lines (line_id);
        """
    )
    for table, rights in TABLES.items():
        op.execute(enable_rls(table, {f"{table}_tenant": ("ALL", TENANT)}))
        op.execute(grant_app(table, rights))


def downgrade() -> None:
    op.execute(f"DROP TABLE {', '.join(reversed(TABLES))};")
