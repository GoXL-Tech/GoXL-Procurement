"""workflow: the company's switch for requisition approval

Approval Workflow Setup, tab "Requisition approval (before RFQ)": "Require approval before
procurement acts". When it is off, a requisition goes straight to procurement: its approval
request is approved at once, every step skipped with the reason `approval_off`.

- approval_settings: one row per company. No row means the switch is on (the default).
- Forced RLS on org_id.

Revision ID: wf_0002
Revises: wf_0001
Create Date: 2026-12-09
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "wf_0002"
down_revision = "wf_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE approval_settings (
          org_id uuid PRIMARY KEY REFERENCES organisations (id),
          requisition_approval boolean NOT NULL DEFAULT true,
          changed_by uuid,
          changed_at timestamptz NOT NULL DEFAULT now()
        );
        """
    )
    op.execute(
        enable_rls(
            "approval_settings",
            {
                "approval_settings_tenant_select": ("SELECT", TENANT),
                "approval_settings_tenant_insert": ("INSERT", TENANT),
                "approval_settings_tenant_update": ("UPDATE", TENANT),
            },
        )
    )
    op.execute(grant_app("approval_settings", ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    op.execute("DROP TABLE approval_settings;")
