"""workflow: leave hand-over of approvals (founder decision W6, 10 Dec 2026)

"Who approves when the approver is on leave? The company: the approver informs the
company, and the company hands over the approvals for those days to someone else."

- approval_delegations: one hand-over - whose approvals (from_user_id), to whom
  (to_user_id), the first and last day, the reason, who set it up, and when it was
  cancelled. Forced RLS on org_id.
- approval_steps.on_behalf_of: the approver a step was decided for, when the person who
  decided it held the hand-over (acted_by is always the person who pressed the button).

Revision ID: wf_0003
Revises: wf_0002
Create Date: 2026-12-10
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "wf_0003"
down_revision = "wf_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE approval_delegations (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          from_user_id uuid NOT NULL,
          to_user_id uuid NOT NULL,
          starts_on date NOT NULL,
          ends_on date NOT NULL,
          reason varchar(500),
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          cancelled_by uuid,
          cancelled_at timestamptz,
          CHECK (from_user_id <> to_user_id),
          CHECK (ends_on >= starts_on)
        );
        CREATE INDEX ix_approval_delegations_to ON approval_delegations (org_id, to_user_id);
        CREATE INDEX ix_approval_delegations_from ON approval_delegations (org_id, from_user_id);
        ALTER TABLE approval_steps ADD COLUMN on_behalf_of uuid;
        """
    )
    op.execute(
        enable_rls(
            "approval_delegations",
            {
                "approval_delegations_tenant_select": ("SELECT", TENANT),
                "approval_delegations_tenant_insert": ("INSERT", TENANT),
                "approval_delegations_tenant_update": ("UPDATE", TENANT),
            },
        )
    )
    op.execute(grant_app("approval_delegations", ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    op.execute("ALTER TABLE approval_steps DROP COLUMN on_behalf_of;")
    op.execute("DROP TABLE approval_delegations;")
