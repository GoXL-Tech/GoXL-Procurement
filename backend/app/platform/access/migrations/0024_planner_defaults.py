"""access: AI Procurement Planner defaults (role-screen-access.md)

**Seeing the plan** is the screen table's own row: Super Admin and the eight below. The
Super Admin needs no row, holding every company permission by rule (ADR-0016).

**Telling engineering** follows the documented "Send notifications" action - Procurement
Manager, Procurement Officer, Project Manager - narrowed to those who can also open this
screen, which leaves Accounts / Finance out.

**Keeping the plan has no row in the action table at all.** It is given here to the
people who raise requisitions, because a plan row is the thing that becomes one: Project
Manager, Engineer-in-charge, Engineering Head, Engineering Officer, Department Head. The
Store Manager raises requisitions too but cannot open this screen, so they are left out.
That is a reading, not a founder's instruction, and it is written down as an open
question rather than left to be discovered in the code: a Super Admin can take the
permission away per role or per person today, and the default should be corrected if the
answer is narrower.

Revision ID: acc_0024
Revises: acc_0023
Create Date: 2026-12-29
"""

from alembic import op

revision = "acc_0024"
down_revision = "acc_0023"
branch_labels = None
depends_on = None

SOURCE = "role-screen-access.md: AI Procurement Planner (manage: read of the action table)"
SEES = (
    "ceo",
    "procurement_manager",
    "procurement_officer",
    "project_manager",
    "engineer_in_charge",
    "engineering_head",
    "engineering_officer",
    "department_head",
)
KEEPS = (
    "project_manager",
    "engineer_in_charge",
    "engineering_head",
    "engineering_officer",
    "department_head",
)
TELLS = ("procurement_manager", "procurement_officer", "project_manager")
DEFAULTS = {"planner.view": SEES, "planner.manage": KEEPS, "planner.notify": TELLS}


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
        " ('planner.view', 'planner.manage', 'planner.notify');"
    )
