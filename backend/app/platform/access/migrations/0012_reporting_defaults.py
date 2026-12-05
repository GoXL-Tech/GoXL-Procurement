"""access: Past Data & Forecast defaults (role-screen-access.md, prototype PERM "history")

See the screen (`reporting.view`): CEO, Procurement Manager, Procurement Officer,
Accounts / Finance. Importing past data (`reporting.import`) stays with the Super Admin,
who has every permission by rule (prototype ACT "import_history": Super Admin only).

Revision ID: acc_0012
Revises: acc_0011
Create Date: 2026-12-05
"""

from alembic import op

revision = "acc_0012"
down_revision = "acc_0011"
branch_labels = None
depends_on = None

ROLES = ("ceo", "procurement_manager", "procurement_officer", "accounts_finance")


def upgrade() -> None:
    values = ", ".join(
        f"('{r}', 'reporting.view', 'prototype PERM: history; role-screen-access.md')"
        for r in ROLES
    )
    op.execute(
        "INSERT INTO role_default_permissions (role_code, permission_id, source)"
        f" VALUES {values} ON CONFLICT DO NOTHING;"
    )


def downgrade() -> None:
    op.execute("DELETE FROM role_default_permissions WHERE permission_id = 'reporting.view';")
