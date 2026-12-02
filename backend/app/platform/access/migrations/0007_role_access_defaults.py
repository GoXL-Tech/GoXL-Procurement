"""access: role access defaults from the reference prototype (first built screens)

docs/founder-requirements/role-screen-access.md (prototype PERM table, adopted as the
default on 30 Nov 2026), for the screens built so far:
- Vendor Management (`vendors.view`): Procurement Manager, Procurement Officer (PERM).
- Notification Center, sending reminders (`notifications.send`): Procurement Manager,
  Procurement Officer, Project Manager, Accounts / Finance (ACT "notify").
Companies can change this in Users & Access Control.

Revision ID: acc_0007
Revises: acc_0006
Create Date: 2026-11-30
"""

from alembic import op

revision = "acc_0007"
down_revision = "acc_0006"
branch_labels = None
depends_on = None

ROWS = [
    ("procurement_manager", "vendors.view", "prototype PERM: vendors page"),
    ("procurement_officer", "vendors.view", "prototype PERM: vendors page"),
    ("procurement_manager", "notifications.send", "prototype ACT: notify"),
    ("procurement_officer", "notifications.send", "prototype ACT: notify"),
    ("project_manager", "notifications.send", "prototype ACT: notify"),
    ("accounts_finance", "notifications.send", "prototype ACT: notify"),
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
