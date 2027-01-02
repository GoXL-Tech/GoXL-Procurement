"""materials: how much of a material a project had ordered before this system was used

One row per material on a project, typed in once when the company starts: the quantity and
what it cost ex-GST. The orders themselves stay where they were made.

Revision ID: mat_0004
Revises: mat_0003
Create Date: 2027-01-02
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "mat_0004"
down_revision = "mat_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE material_openings (
          project_line_id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          ordered_qty numeric(18,4) NOT NULL CHECK (ordered_qty >= 0),
          value_paise bigint NOT NULL CHECK (value_paise >= 0),
          updated_by uuid NOT NULL,
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT fk_material_openings_line FOREIGN KEY (org_id, project_line_id)
            REFERENCES material_project_lines (org_id, id)
        );
        CREATE INDEX ix_material_openings_org ON material_openings (org_id);
        """
    )
    op.execute(enable_rls("material_openings", {"material_openings_tenant": ("ALL", TENANT)}))
    op.execute(grant_app("material_openings", ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    op.execute("DROP TABLE material_openings")
