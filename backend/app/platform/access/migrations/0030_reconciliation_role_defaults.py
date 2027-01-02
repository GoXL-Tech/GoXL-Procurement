"""access: who reconciles material use

The approved design's own role table for the page. Whoever has the page enters the figures.

Revision ID: acc_0030
Revises: acc_0029
Create Date: 2027-01-02
"""

from alembic import op

revision = "acc_0030"
down_revision = "acc_0029"
branch_labels = None
depends_on = None

SOURCE = "approved design v2.5, role table"
PERMISSIONS = ("reconciliation.view", "reconciliation.record")
ROLES = (
    "procurement_manager",
    "project_manager",
    "engineering_head",
    "engineer_in_charge",
    "procurement_officer",
    "store_manager",
    "store_in_charge",
)


def upgrade() -> None:
    values = ", ".join(f"('{r}', '{p}', '{SOURCE}')" for p in PERMISSIONS for r in ROLES)
    op.execute(
        "INSERT INTO role_default_permissions (role_code, permission_id, source)"
        f" VALUES {values} ON CONFLICT DO NOTHING;"
    )


def downgrade() -> None:
    ids = ", ".join(f"'{p}'" for p in PERMISSIONS)
    op.execute(f"DELETE FROM role_default_permissions WHERE permission_id IN ({ids});")
