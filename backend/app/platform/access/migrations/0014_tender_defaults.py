"""access: Tender & Project Plan defaults (role-screen-access.md, screen table line 61)

See the screen (`capex.tender.view`): CEO, Procurement Manager, Project Manager,
Engineer-in-charge, Engineering Head, Engineering Officer, Department Head - and the Super
Admin, who holds every permission by rule (ADR-0016). The Procurement Officer is the one
buyer role without a tick, so it is not here.

Recording a decision on a clause (`capex.tender.review`) goes to **the same roles**, on the
founder's instruction (8 Dec 2026). That is a decision, not a reading of a source: the PERM
table gives those roles the page, but the prototype's ACT table has **no row** for
reviewing a tender clause, and the journey PDF puts "reviews tender clauses" in the AI
column, so nothing says who signs one off. In the prototype the comment box and "mark
reviewed" are gated by page access alone, which is the behaviour this follows. Registered
as a question for the founder (ownership register O-10): if review should be narrower, a
Super Admin can take the permission away per role or per person today.

The setup wizard's own permissions (`capex.view`, `capex.manage`) stay Super Admin only -
"Set up projects" is a Super Admin screen - so they are deliberately not granted here.

Revision ID: acc_0014
Revises: acc_0013
Create Date: 2026-12-08
"""

from alembic import op

revision = "acc_0014"
down_revision = "acc_0013"
branch_labels = None
depends_on = None

SOURCE = "role-screen-access.md: Tender & Project Plan (review: founder, 8 Dec 2026)"
ROLES = (
    "ceo",
    "procurement_manager",
    "project_manager",
    "engineer_in_charge",
    "engineering_head",
    "engineering_officer",
    "department_head",
)
DEFAULTS = {"capex.tender.view": ROLES, "capex.tender.review": ROLES}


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
        " ('capex.tender.view', 'capex.tender.review');"
    )
