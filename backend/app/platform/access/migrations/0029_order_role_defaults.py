"""access: who records for a vendor, who writes the order terms, who may start an RFQ

The approved design lets whoever buys record a vendor's word, and lets a Project Manager
start an RFQ for an approved requisition; releasing it stays with the Procurement Manager.

Revision ID: acc_0029
Revises: acc_0028
Create Date: 2027-01-02
"""

from alembic import op

revision = "acc_0029"
down_revision = "acc_0028"
branch_labels = None
depends_on = None

SOURCE = "approved design v2.5"
DEFAULTS = {
    "purchase_orders.record": ("procurement_manager", "procurement_officer", "project_manager"),
    "purchase_orders.terms": ("procurement_manager",),
    "rfq.view": ("project_manager",),
    "rfq.create": ("project_manager",),
}


def _rows() -> list[tuple[str, str]]:
    return [(role, permission) for permission, roles in DEFAULTS.items() for role in roles]


def upgrade() -> None:
    values = ", ".join(f"('{r}', '{p}', '{SOURCE}')" for r, p in _rows())
    op.execute(
        "INSERT INTO role_default_permissions (role_code, permission_id, source)"
        f" VALUES {values} ON CONFLICT DO NOTHING;"
    )


def downgrade() -> None:
    for role, permission in _rows():
        op.execute(
            "DELETE FROM role_default_permissions"
            f" WHERE role_code = '{role}' AND permission_id = '{permission}'"
            f" AND source = '{SOURCE}';"
        )
