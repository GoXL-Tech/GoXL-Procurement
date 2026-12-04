"""access: a company may rename its designations

"Rename designations" is one of the actions on Organisation Setup & Rules (screen 3). The
thirteen system roles are fixed - permissions, approval chains and the whole of `access`
are keyed on their codes - but what a company *calls* them is its own business: an EPC
contractor's "Engineer-in-charge" is a manufacturer's "Plant Engineer".

Only the label moves. A row here never changes who may do what.

Revision ID: acc_0011
Revises: acc_0010
Create Date: 2026-12-04
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "acc_0011"
down_revision = "acc_0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE org_role_names (
          org_id uuid NOT NULL REFERENCES organisations (id),
          role_code varchar(40) NOT NULL REFERENCES system_roles (code),
          name varchar(80) NOT NULL
            CONSTRAINT ck_org_role_names_name CHECK (btrim(name) <> ''),
          updated_by uuid,
          updated_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (org_id, role_code)
        );
        """
    )
    op.execute(enable_rls("org_role_names", {"org_role_names_tenant": ("ALL", TENANT)}))
    op.execute(grant_app("org_role_names", ["SELECT", "INSERT", "UPDATE", "DELETE"]))


def downgrade() -> None:
    op.execute("DROP TABLE org_role_names")
