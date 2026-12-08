"""access: Market Rate Intelligence defaults (role-screen-access.md "Market Rate Intelligence")

See the screen (`market_rates.view`): Procurement Manager and Procurement Officer; the Super
Admin has every permission by rule. Loading the official price files every company reads
(`market_rates.publish`) is provider-level: the Platform Administrator (GoXL).

Revision ID: acc_0015
Revises: acc_0014
Create Date: 2026-12-08
"""

from alembic import op

revision = "acc_0015"
down_revision = "acc_0014"
branch_labels = None
depends_on = None

SOURCE = "role-screen-access.md: Market Rate Intelligence"
DEFAULTS = {
    "market_rates.view": ("procurement_manager", "procurement_officer"),
    "market_rates.publish": ("platform_administrator",),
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
        " ('market_rates.view', 'market_rates.publish');"
    )
