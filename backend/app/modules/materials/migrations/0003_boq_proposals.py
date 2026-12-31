"""materials: BOQ lines waiting for a person.

A confirmed BOQ line whose code the Master does not hold is kept here until somebody says
which material it is, adds it as a new one, or dismisses it. One row per BOQ line, so a
repeated event adds nothing.

Revision ID: mat_0003
Revises: mat_0002
Create Date: 2026-12-30
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "mat_0003"
down_revision = "mat_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE material_boq_proposals (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES organisations (id),
            project_id uuid NOT NULL,
            draft_id uuid NOT NULL,
            line_ref uuid NOT NULL,
            item_code text,
            description text NOT NULL,
            uom text NOT NULL,
            category text,
            quantity numeric(18, 4) NOT NULL,
            tender_rate_paise bigint NOT NULL,
            capex_rate_paise bigint NOT NULL,
            reason text NOT NULL,
            status varchar(12) NOT NULL DEFAULT 'pending',
            item_id uuid REFERENCES material_items (id),
            decided_by uuid,
            decided_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_material_boq_proposals_status
                CHECK (status IN ('pending', 'accepted', 'dismissed')),
            CONSTRAINT ck_material_boq_proposals_decided
                CHECK ((status = 'pending') = (decided_at IS NULL)),
            CONSTRAINT uq_material_boq_proposals_line UNIQUE (org_id, line_ref)
        );
        CREATE INDEX ix_material_boq_proposals_project
          ON material_boq_proposals (org_id, project_id, status);
        """
    )
    name = "material_boq_proposals"
    op.execute(enable_rls(name, {f"{name}_tenant": ("ALL", TENANT)}))
    op.execute(grant_app(name, ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    op.execute("DROP TABLE material_boq_proposals")
