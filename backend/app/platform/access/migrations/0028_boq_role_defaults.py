"""access: who works with costs, rules, BOQ changes, client bills and the schedule

The approved design's own role table for those pages. A BOQ becomes a project only through
the Super Admin (`costing.create`), as with the setup wizard, so that right is in no role.

Revision ID: acc_0028
Revises: acc_0027
Create Date: 2027-01-02
"""

from alembic import op

revision = "acc_0028"
down_revision = "acc_0027"
branch_labels = None
depends_on = None

SOURCE = "approved design v2.5, role table"
CEO, PM, PO, PRJ = "ceo", "procurement_manager", "procurement_officer", "project_manager"
EIC, EH, EO = "engineer_in_charge", "engineering_head", "engineering_officer"
AF, SM, SI = "accounts_finance", "store_manager", "store_in_charge"
DEFAULTS = {
    "costing.view": (PM, PRJ, EH, CEO, AF),
    "costing.manage": (PM, PRJ, EH),
    "costing.rules.view": (PM, PRJ, EH, PO, EIC, SM, SI),
    "costing.rules.decide": (PM, PRJ, EH),
    "costing.revisions.view": (PM, PRJ, EH, EIC, CEO),
    "costing.revisions.raise": (PM, PRJ, EH, EIC),
    "costing.revisions.approve": (PM, PRJ, EH, CEO),
    "client_billing.view": (PM, PRJ, EIC, CEO, AF),
    "client_billing.manage": (PM, PRJ, EIC, AF),
    "schedule.view": (PRJ, EH, PM, PO, EIC, EO, CEO),
    "schedule.manage": (PRJ, EH, PM),
}


def upgrade() -> None:
    values = ", ".join(
        f"('{r}', '{p}', '{SOURCE}')" for p, roles in DEFAULTS.items() for r in roles
    )
    op.execute(
        "INSERT INTO role_default_permissions (role_code, permission_id, source)"
        f" VALUES {values} ON CONFLICT DO NOTHING;"
    )


def downgrade() -> None:
    ids = ", ".join(f"'{p}'" for p in DEFAULTS)
    op.execute(f"DELETE FROM role_default_permissions WHERE permission_id IN ({ids});")
