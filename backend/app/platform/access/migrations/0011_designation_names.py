"""access: a company may rename its designations

"Rename designations" is one of the actions on Organisation Setup & Rules (screen 3). The
thirteen system roles are fixed - permissions, approval chains and the whole of `access`
are keyed on their codes - but what a company *calls* them is its own business: an EPC
contractor's "Engineer-in-charge" is a manufacturer's "Plant Engineer".

Only the label moves. A row here never changes who may do what.

Numbering: this step was first written as acc_0010 on the same day as the GST defaults
(also acc_0010). GST was merged first, so this one is acc_0011 and comes after it. A database
that already ran this step under the old number skips the table here and is given the GST
defaults it never received; nothing is lost either way.

Revision ID: acc_0011
Revises: acc_0010
Create Date: 2026-12-04
"""

from alembic import op
from sqlalchemy import text

from app.core.sql import TENANT, enable_rls, grant_app

revision = "acc_0011"
down_revision = "acc_0010"
branch_labels = None
depends_on = None


GST_ROLES = ("procurement_manager", "accounts_finance", "ceo")


def upgrade() -> None:
    if op.get_bind().execute(text("SELECT to_regclass('org_role_names')")).scalar():
        # Ran before under the old number acc_0010, so acc_0010 (GST) never did.
        values = ", ".join(
            f"('{r}', 'payables.gst.view', 'prototype PERM: gst; role-screen-access.md')"
            for r in GST_ROLES
        )
        op.execute(
            "INSERT INTO role_default_permissions (role_code, permission_id, source)"
            f" VALUES {values} ON CONFLICT DO NOTHING;"
        )
        return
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
