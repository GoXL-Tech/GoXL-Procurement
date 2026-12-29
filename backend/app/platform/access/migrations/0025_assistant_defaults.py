"""access: AI Procurement Assistant defaults (role-screen-access.md)

The screen table's own row: Super Admin and the eight below. The CEO, the Engineering
Officer and the Department Head are **not** ticked there, so they are not given it here.
The Super Admin needs no row, holding every company permission by rule (ADR-0016).

This opens the screen and nothing behind it: every answer and every small task is checked
again against the permission of the module it comes from.

Revision ID: acc_0025
Revises: acc_0024
Create Date: 2026-12-29
"""

from alembic import op

revision = "acc_0025"
down_revision = "acc_0024"
branch_labels = None
depends_on = None

SOURCE = "role-screen-access.md: AI Procurement Assistant"
ROLES = (
    "project_manager",
    "procurement_officer",
    "procurement_manager",
    "engineer_in_charge",
    "engineering_head",
    "accounts_finance",
    "store_manager",
    "store_in_charge",
)


def upgrade() -> None:
    values = ", ".join(f"('{role}', 'procurement_assistant.use', '{SOURCE}')" for role in ROLES)
    op.execute(
        "INSERT INTO role_default_permissions (role_code, permission_id, source)"
        f" VALUES {values} ON CONFLICT DO NOTHING;"
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM role_default_permissions WHERE permission_id = 'procurement_assistant.use';"
    )
