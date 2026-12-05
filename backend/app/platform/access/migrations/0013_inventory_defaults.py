"""access: Inventory & Assets defaults (role-screen-access.md screen and action tables)

See the screen (`inventory.view`): CEO, Procurement Manager, Procurement Officer, Project
Manager, Engineer-in-charge, Engineering Head, Accounts / Finance, Store Manager, Store
In-charge. Move stock (`inventory.stock.move`, prototype ACT "stock_move"): Project Manager,
Engineer-in-charge, Store Manager. Edit assets (`inventory.assets.manage`, ACT
"asset_edit"): Project Manager, Store Manager. Adding stores (`inventory.stores.manage`)
stays with the Super Admin ("Set up projects": Super Admin only), who has every permission
by rule. Store roles act only for their own stores (BR-404), enforced by the module.

Revision ID: acc_0013
Revises: acc_0012
Create Date: 2026-12-05
"""

from alembic import op

revision = "acc_0013"
down_revision = "acc_0012"
branch_labels = None
depends_on = None

SOURCE = "role-screen-access.md: Inventory & Assets"
DEFAULTS = {
    "inventory.view": (
        "ceo",
        "procurement_manager",
        "procurement_officer",
        "project_manager",
        "engineer_in_charge",
        "engineering_head",
        "accounts_finance",
        "store_manager",
        "store_in_charge",
    ),
    "inventory.stock.move": ("project_manager", "engineer_in_charge", "store_manager"),
    "inventory.assets.manage": ("project_manager", "store_manager"),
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
        "DELETE FROM role_default_permissions WHERE permission_id IN"
        " ('inventory.view', 'inventory.stock.move', 'inventory.assets.manage');"
    )
