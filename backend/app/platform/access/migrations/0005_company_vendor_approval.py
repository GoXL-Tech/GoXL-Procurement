"""access: vendors are checked by each company, not by GoXL (founder decision 25 Nov 2026)

`vendors.verify` (Platform Administrator, global vendor verification) no longer exists.
Super Admin now receives every tenant permission by rule (access.service.role_permissions),
including the new step-1 `vendors.relationship.check`, so no rows are needed for it.

Revision ID: acc_0005
Revises: acc_0004
Create Date: 2026-11-25
"""

from alembic import op

revision = "acc_0005"
down_revision = "acc_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DELETE FROM role_default_permissions WHERE permission_id = 'vendors.verify';")


def downgrade() -> None:
    op.execute(
        "INSERT INTO role_default_permissions (role_code, permission_id, source) VALUES"
        " ('platform_administrator', 'vendors.verify', 'ADR-0003/0004: global vendor verification')"
        " ON CONFLICT DO NOTHING;"
    )
