"""access: Receive Material defaults (role-screen-access.md and the prototype)

See the screen (`receiving.view`, row "Receive Material"): Procurement Manager, Procurement
Officer, Project Manager, Engineer-in-charge, Engineering Head, Store Manager, Store
In-charge. Record a challan and GRN (`receiving.record`, action "Record a goods receipt"):
Procurement Manager, Procurement Officer, Engineer-in-charge, Engineering Head, Engineering
Officer, Department Head, Store Manager, Store In-charge. Confirm a receipt
(`receiving.confirm`): the prototype's engineering in-charge - Project Manager,
Engineer-in-charge, Engineering Head. The Super Admin has every permission by rule. Store
roles act only for their own stores (BR-404), enforced by the module.

Revision ID: acc_0016
Revises: acc_0015
Create Date: 2026-12-09
"""

from alembic import op

revision = "acc_0016"
down_revision = "acc_0015"
branch_labels = None
depends_on = None

SOURCE = "role-screen-access.md: Receive Material; prototype inCharge()"
DEFAULTS = {
    "receiving.view": (
        "procurement_manager",
        "procurement_officer",
        "project_manager",
        "engineer_in_charge",
        "engineering_head",
        "store_manager",
        "store_in_charge",
    ),
    "receiving.record": (
        "procurement_manager",
        "procurement_officer",
        "engineer_in_charge",
        "engineering_head",
        "engineering_officer",
        "department_head",
        "store_manager",
        "store_in_charge",
    ),
    "receiving.confirm": ("project_manager", "engineer_in_charge", "engineering_head"),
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
        " ('receiving.view', 'receiving.record', 'receiving.confirm');"
    )
