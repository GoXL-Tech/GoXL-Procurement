"""access: Bulk Orders & Call-offs defaults (role-screen-access.md)

- See the screen (`bulk_orders.view`): the row "Bulk Orders & Call-offs" - CEO,
  Procurement Manager, Procurement Officer, Project Manager, Engineer-in-Charge,
  Engineering Head, Engineering Officer, Department Head.
- "Create a bulk order" (`bulk_orders.create`, also closing its balance): Procurement
  Manager.
- "Allocate a bulk order" (`bulk_orders.allocate`): Procurement Manager and Officer.
- "Release a call-off" (`bulk_orders.release`): Procurement Manager and Officer, Project
  Manager, Engineer-in-Charge, Engineering Head, Department Head.
The Super Admin has every permission by rule.

Revision ID: acc_0020
Revises: acc_0019
Create Date: 2026-12-10
"""

from alembic import op

revision = "acc_0020"
down_revision = "acc_0019"
branch_labels = None
depends_on = None

SOURCE = "role-screen-access.md: Bulk Orders & Call-offs"
DEFAULTS = {
    "bulk_orders.view": (
        "ceo",
        "procurement_manager",
        "procurement_officer",
        "project_manager",
        "engineer_in_charge",
        "engineering_head",
        "engineering_officer",
        "department_head",
    ),
    "bulk_orders.create": ("procurement_manager",),
    "bulk_orders.allocate": ("procurement_manager", "procurement_officer"),
    "bulk_orders.release": (
        "procurement_manager",
        "procurement_officer",
        "project_manager",
        "engineer_in_charge",
        "engineering_head",
        "department_head",
    ),
}


def upgrade() -> None:
    values = ", ".join(
        f"('{role}', '{perm}', '{SOURCE}')" for perm, roles in DEFAULTS.items() for role in roles
    )
    op.execute(
        "INSERT INTO role_default_permissions (role_code, permission_id, source)"
        f" VALUES {values} ON CONFLICT DO NOTHING;"
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM role_default_permissions WHERE permission_id IN ("
        + ", ".join(f"'{p}'" for p in DEFAULTS)
        + ");"
    )
