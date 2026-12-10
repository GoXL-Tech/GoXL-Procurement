"""access: Analytics & Reports defaults (role-screen-access.md row "Analytics & Reports")

See the screen and export its reports (`reporting.reports.view`): CEO, Procurement
Manager, Accounts / Finance - the ticks on that row. The Super Admin has every permission
by rule. The screen's Audit log tab is the history log (`history.view`), which stays with
the Super Admin ("History log ... Super Admin only").

Revision ID: acc_0019
Revises: acc_0018
Create Date: 2026-12-10
"""

from alembic import op

revision = "acc_0019"
down_revision = "acc_0018"
branch_labels = None
depends_on = None

ROLES = ("ceo", "procurement_manager", "accounts_finance")


def upgrade() -> None:
    values = ", ".join(
        f"('{r}', 'reporting.reports.view', 'role-screen-access.md: Analytics & Reports')"
        for r in ROLES
    )
    op.execute(
        "INSERT INTO role_default_permissions (role_code, permission_id, source)"
        f" VALUES {values} ON CONFLICT DO NOTHING;"
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM role_default_permissions WHERE permission_id = 'reporting.reports.view';"
    )
