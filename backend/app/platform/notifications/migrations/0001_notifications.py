"""Notifications: private user inbox with forced tenant and recipient isolation.

Revision ID: not_0001
Revises:
Create Date: 2026-11-30
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "not_0001"
down_revision = None
branch_labels = ("notifications",)
depends_on = ("core_0001", "org_0001")

# A logged-in user may read and mark only their own notifications.
# A trusted internal module can create an alert for any user in its tenant.
OWN = (
    f"({TENANT}) AND "
    "recipient_user_id = nullif(current_setting('app.user_id', true), '')::uuid"
)


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE notifications (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES organisations (id),
            recipient_user_id uuid NOT NULL,
            source_module varchar(64) NOT NULL,
            title varchar(200) NOT NULL,
            body varchar(2000) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            read_at timestamptz
        );
        CREATE INDEX ix_notifications_inbox
          ON notifications (org_id, recipient_user_id, created_at DESC, id DESC);
        CREATE INDEX ix_notifications_unread
          ON notifications (org_id, recipient_user_id, created_at DESC)
          WHERE read_at IS NULL;
        """
    )
    op.execute(
        enable_rls(
            "notifications",
            {
                "notifications_recipient_select": ("SELECT", OWN),
                "notifications_tenant_insert": ("INSERT", TENANT),
                "notifications_recipient_update": ("UPDATE", OWN),
            },
        )
    )
    op.execute(grant_app("notifications", ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    op.execute("DROP TABLE notifications;")
