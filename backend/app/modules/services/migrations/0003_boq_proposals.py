"""services: BOQ lines waiting for a person.

A confirmed BOQ line whose code the Master does not hold is kept here until somebody says
which service it is, adds it as a new one, or dismisses it. One row per BOQ line, so a
repeated event adds nothing.

Revision ID: svc_0003
Revises: svc_0002
Create Date: 2026-12-30
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "svc_0003"
down_revision = "svc_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE service_boq_proposals (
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
            item_id uuid REFERENCES service_items (id),
            decided_by uuid,
            decided_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_service_boq_proposals_status
                CHECK (status IN ('pending', 'accepted', 'dismissed')),
            CONSTRAINT ck_service_boq_proposals_decided
                CHECK ((status = 'pending') = (decided_at IS NULL)),
            CONSTRAINT uq_service_boq_proposals_line UNIQUE (org_id, line_ref)
        );
        CREATE INDEX ix_service_boq_proposals_project
          ON service_boq_proposals (org_id, project_id, status);
        """
    )
    name = "service_boq_proposals"
    op.execute(enable_rls(name, {f"{name}_tenant": ("ALL", TENANT)}))
    op.execute(grant_app(name, ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    op.execute("DROP TABLE service_boq_proposals")
