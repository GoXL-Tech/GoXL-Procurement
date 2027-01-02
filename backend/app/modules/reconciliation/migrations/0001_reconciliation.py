"""reconciliation: how far the work is and how much material it really used

One row per material of a project's BOQ, by the BOQ's own key for it, so a later change of
the BOQ keeps what was entered. What is needed, ordered and received is never copied here.

Revision ID: rcn_0001
Revises:
Create Date: 2027-01-02
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "rcn_0001"
down_revision = None
branch_labels = ("reconciliation",)
depends_on = ("org_0001", "prj_0001", "cst_0001")

TABLE = "material_reconciliation"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE material_reconciliation (
          org_id uuid NOT NULL REFERENCES organisations (id),
          project_id uuid NOT NULL REFERENCES projects (id),
          item_key varchar(300) NOT NULL,
          done_percent numeric(5, 2) NOT NULL DEFAULT 0
            CONSTRAINT ck_material_reconciliation_done CHECK (done_percent BETWEEN 0 AND 100),
          used numeric(15, 3) NOT NULL DEFAULT 0 CHECK (used >= 0),
          received numeric(15, 3) NOT NULL DEFAULT 0 CHECK (received >= 0),
          updated_by uuid NOT NULL,
          updated_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (project_id, item_key)
        );
        """
    )
    op.execute(enable_rls(TABLE, {f"{TABLE}_tenant": ("ALL", TENANT)}))
    op.execute(grant_app(TABLE, ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    op.execute(f"DROP TABLE {TABLE};")
