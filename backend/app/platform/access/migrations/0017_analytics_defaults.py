"""access: Dashboard and CEO Summary defaults (role-screen-access.md, screen table)

Dashboard (`analytics.dashboard.view`): Procurement Manager and Officer, Project Manager,
Engineer-in-charge, Engineering Head, Engineering Officer, Department Head, Accounts /
Finance - the eight ticks on that row - plus the Super Admin, who holds every permission by
rule (ADR-0016). **The CEO has no tick on the Dashboard row** and is deliberately not here:
the CEO's screen is the next one.

CEO Summary (`analytics.ceo_summary.view`): the CEO. The row ticks Super Admin and CEO
only, and the Super Admin needs no row.

Which of the four dashboards a person lands on is not a permission: it follows their
designation, by the reference prototype's own map, and anybody holding the Dashboard
permission may ask for another view by name. That is a reading of the same company's
numbers they can already see, narrowed by each owning module's project scope.

Revision ID: acc_0017
Revises: acc_0016
Create Date: 2026-12-09
"""

from alembic import op

revision = "acc_0017"
down_revision = "acc_0016"
branch_labels = None
depends_on = None

SOURCE = "role-screen-access.md: Dashboard / CEO Summary"
DEFAULTS = {
    "analytics.dashboard.view": (
        "procurement_manager",
        "procurement_officer",
        "project_manager",
        "engineer_in_charge",
        "engineering_head",
        "engineering_officer",
        "department_head",
        "accounts_finance",
    ),
    "analytics.ceo_summary.view": ("ceo",),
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
        " ('analytics.dashboard.view', 'analytics.ceo_summary.view');"
    )
