"""access: the Procurement Manager checks new vendors by default (founder, V6, 10 Dec 2026)

Step 1 of a company's vendor approval ("check": documents and GST / PAN) is now held by
the Procurement Manager by default, besides the Super Admin (who has every permission by
rule). The company can still give it to anyone else or take it away (Access screen).

Revision ID: acc_0021
Revises: acc_0020
Create Date: 2026-12-10
"""

from alembic import op

revision = "acc_0021"
down_revision = "acc_0020"
branch_labels = None
depends_on = None

SOURCE = "founder decision V6 (10 Dec 2026): Procurement Manager checks vendors"


def upgrade() -> None:
    op.execute(
        "INSERT INTO role_default_permissions (role_code, permission_id, source)"
        f" VALUES ('procurement_manager', 'vendors.relationship.check', '{SOURCE}')"
        " ON CONFLICT DO NOTHING;"
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM role_default_permissions WHERE role_code = 'procurement_manager'"
        " AND permission_id = 'vendors.relationship.check';"
    )
