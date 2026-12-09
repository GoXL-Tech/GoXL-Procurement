"""access: purchase invoice defaults (role-screen-access.md and the prototype)

See the invoices (`invoices.view`, row "POs, Delivery & Invoices"): every company role on
that row except the Store In-charge, whose view of the screen the prototype stops at
"Delivery & GRN". Record, verify, override and return an invoice (`invoices.verify`, action
"Verify an invoice", prototype `verify_inv`): Accounts / Finance. Paying it needs
`payables.pay` as for every other bill. The Super Admin has every permission by rule.

Revision ID: acc_0018
Revises: acc_0017
Create Date: 2026-12-09
"""

from alembic import op

revision = "acc_0018"
down_revision = "acc_0017"
branch_labels = None
depends_on = None

SOURCE = "role-screen-access.md: POs, Delivery & Invoices; prototype verify_inv"
DEFAULTS = {
    "invoices.view": (
        "ceo",
        "procurement_manager",
        "procurement_officer",
        "project_manager",
        "engineer_in_charge",
        "engineering_head",
        "engineering_officer",
        "department_head",
        "accounts_finance",
        "store_manager",
    ),
    "invoices.verify": ("accounts_finance",),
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
        " ('invoices.view', 'invoices.verify');"
    )
