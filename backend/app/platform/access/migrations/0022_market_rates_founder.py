"""access: Market Rates - the CEO sees it; the Procurement Manager links rupee rates

Founder decisions of 10 Dec 2026:
- MR-2: the CEO sees Market Rate Intelligence (`market_rates.view`).
- MR-1: the company can change how a material's rupee market rate is worked out from the
  official index (`market_rates.manage`): the Procurement Manager by default, besides the
  Super Admin (every permission by rule).

Revision ID: acc_0022
Revises: acc_0021
Create Date: 2026-12-10
"""

from alembic import op

revision = "acc_0022"
down_revision = "acc_0021"
branch_labels = None
depends_on = None

ROWS = (
    ("ceo", "market_rates.view", "founder decision MR-2 (10 Dec 2026): CEO sees Market Rates"),
    (
        "procurement_manager",
        "market_rates.manage",
        "founder decision MR-1 (10 Dec 2026): the company sets rupee market rates",
    ),
)


def upgrade() -> None:
    values = ", ".join(f"('{r}', '{p}', '{s}')" for r, p, s in ROWS)
    op.execute(
        "INSERT INTO role_default_permissions (role_code, permission_id, source)"
        f" VALUES {values} ON CONFLICT DO NOTHING;"
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM role_default_permissions WHERE (role_code, permission_id) IN"
        " (('ceo', 'market_rates.view'), ('procurement_manager', 'market_rates.manage'));"
    )
