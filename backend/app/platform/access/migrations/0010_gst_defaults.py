"""access: GST Verification defaults (role-screen-access.md, prototype PERM "gst")

See GST Verification (`payables.gst.view`): Procurement Manager, Accounts / Finance, CEO.
Holding, releasing and reconciling by hand use `payables.pay` (Accounts), as in the
prototype (DB.can('pay')).

Revision ID: acc_0010
Revises: acc_0009
Create Date: 2026-12-05
"""

from alembic import op

revision = "acc_0010"
down_revision = "acc_0009"
branch_labels = None
depends_on = None

ROLES = ("procurement_manager", "accounts_finance", "ceo")


def upgrade() -> None:
    values = ", ".join(
        f"('{r}', 'payables.gst.view', 'prototype PERM: gst; role-screen-access.md')" for r in ROLES
    )
    op.execute(
        "INSERT INTO role_default_permissions (role_code, permission_id, source)"
        f" VALUES {values} ON CONFLICT DO NOTHING;"
    )


def downgrade() -> None:
    op.execute("DELETE FROM role_default_permissions WHERE permission_id = 'payables.gst.view';")
