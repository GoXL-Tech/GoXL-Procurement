"""access: Party Ledger defaults (role-screen-access.md, prototype PERM / ACT)

- See the party ledger (`payables.view`): Procurement Manager, Procurement Officer,
  Accounts / Finance, CEO (prototype PERM "ledger").
- Record and release payments, add UTRs (`payables.pay`): Accounts / Finance (prototype
  ACT "pay": "only the accountant releases payment"; the Super Admin holds every right).
- Opening balances and reversals (`payables.manage`): Accounts / Finance.

Revision ID: acc_0008
Revises: acc_0007
Create Date: 2026-12-01
"""

from alembic import op

revision = "acc_0008"
down_revision = "acc_0007"
branch_labels = None
depends_on = None

ROWS = [
    ("procurement_manager", "payables.view", "prototype PERM: ledger"),
    ("procurement_officer", "payables.view", "prototype PERM: ledger"),
    ("accounts_finance", "payables.view", "prototype PERM: ledger"),
    ("ceo", "payables.view", "prototype PERM: ledger"),
    ("accounts_finance", "payables.pay", "prototype ACT: pay"),
    ("accounts_finance", "payables.manage", "prototype ACT: pay (Accounts keeps the ledger)"),
]


def upgrade() -> None:
    values = ", ".join(f"('{r}', '{p}', '{src}; role-screen-access.md')" for r, p, src in ROWS)
    op.execute(
        "INSERT INTO role_default_permissions (role_code, permission_id, source)"
        f" VALUES {values} ON CONFLICT DO NOTHING;"
    )


def downgrade() -> None:
    for role, permission, _ in ROWS:
        op.execute(
            "DELETE FROM role_default_permissions"
            f" WHERE role_code = '{role}' AND permission_id = '{permission}';"
        )
