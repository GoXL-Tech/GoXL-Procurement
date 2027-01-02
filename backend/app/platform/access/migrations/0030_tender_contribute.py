"""access: who works on a tender besides the Super Admin

GoXL, 2 Jan 2027: the Project Manager, the Procurement Manager and the Engineering Head add
tender documents, mark them reviewed and write the team's note on a condition. Accepting,
correcting or rejecting a condition stays with the Super Admin (founder answer O-10).

Revision ID: acc_0030
Revises: acc_0029
Create Date: 2027-01-02
"""

from alembic import op

revision = "acc_0030"
down_revision = "acc_0029"
branch_labels = None
depends_on = None

ROLES = ("project_manager", "procurement_manager", "engineering_head")


def upgrade() -> None:
    values = ", ".join(f"('{r}', 'capex.tender.contribute', 'GoXL, 2 Jan 2027')" for r in ROLES)
    op.execute(
        "INSERT INTO role_default_permissions (role_code, permission_id, source)"
        f" VALUES {values} ON CONFLICT DO NOTHING;"
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM role_default_permissions WHERE permission_id = 'capex.tender.contribute';"
    )
