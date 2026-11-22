"""organisations table

Revision ID: org_0001
Revises:
Create Date: 2026-11-22
"""

from alembic import op

from app.core.sql import enable_rls, grant_app

revision = "org_0001"
down_revision = None
branch_labels = ("organisations",)
depends_on = "core_0001"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE organisations (
          id uuid PRIMARY KEY,
          kind varchar(16) NOT NULL CONSTRAINT ck_organisations_kind
            CHECK (kind IN ('buyer', 'vendor', 'platform')),
          name varchar(200) NOT NULL,
          status varchar(32) NOT NULL DEFAULT 'pending_activation'
            CONSTRAINT ck_organisations_status
            CHECK (status IN ('pending_activation', 'active', 'suspended')),
          created_at timestamptz NOT NULL DEFAULT now()
        );
        """
    )
    # An organisation sees only itself; the platform context can read and manage all rows.
    op.execute(
        enable_rls(
            "organisations",
            {
                "org_self_select": ("SELECT", "id = app_current_org() OR app_is_platform()"),
                "org_platform_insert": ("INSERT", "app_is_platform()"),
                "org_platform_update": ("UPDATE", "app_is_platform()"),
            },
        )
    )
    op.execute(grant_app("organisations", ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    op.execute("DROP TABLE organisations")
