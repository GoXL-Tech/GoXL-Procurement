"""access: buyer finance users see approved vendors' bank details (vendors module)

ADR-0004: bank details are "visible to a buyer only with an APPROVED relationship, only to
finance permission holders; every read audited". The finance designation is Accounts /
Finance (JM p.5). Nobody else holds it by default, not even the Super Admin.

Revision ID: acc_0004
Revises: acc_0003
Create Date: 2026-11-25
"""

from alembic import op

revision = "acc_0004"
down_revision = "acc_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "INSERT INTO role_default_permissions (role_code, permission_id, source) VALUES"
        " ('accounts_finance', 'vendors.bank.view',"
        " 'ADR-0004: bank details only to finance permission holders')"
        " ON CONFLICT DO NOTHING;"
    )


def downgrade() -> None:
    op.execute("DELETE FROM role_default_permissions WHERE permission_id = 'vendors.bank.view';")
