"""notifications: a private in-app inbox, one row per alert for one user.

- notifications: what happened, who must see it, and whether they have read it. Rows are
  written only by other back-end modules through `notifications.public.notify`; nothing a
  browser sends can create one.
- Forced RLS on both `org_id` and `recipient_user_id`: a person reads and marks only their
  own alerts, and one company's alerts are never visible to another.
- The application role may change only `read_at` (column-level GRANT), so an alert's words
  can never be rewritten after it was sent.

Revision ID: not_0001
Revises:
Create Date: 2026-11-30
"""

from alembic import op

from app.core.sql import APP_ROLE, TENANT, enable_rls, grant_app

revision = "not_0001"
down_revision = None
branch_labels = ("notifications",)
depends_on = ("core_0001", "org_0001")

KINDS = "('info', 'action', 'alert')"

# A logged-in person may read and mark only their own alerts.
OWN = f"({TENANT}) AND recipient_user_id = nullif(current_setting('app.user_id', true), '')::uuid"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE notifications (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES organisations (id),
            recipient_user_id uuid NOT NULL,
            source_module varchar(64) NOT NULL,
            event_type varchar(80) NOT NULL,
            kind varchar(16) NOT NULL DEFAULT 'info',
            title varchar(200) NOT NULL,
            body varchar(2000) NOT NULL DEFAULT '',
            subject_type varchar(64),
            subject_id varchar(64),
            link_path varchar(300),
            dedupe_key varchar(200),
            created_at timestamptz NOT NULL DEFAULT now(),
            read_at timestamptz,
            CONSTRAINT ck_notifications_kind CHECK (kind IN {KINDS}),
            CONSTRAINT ck_notifications_title CHECK (btrim(title) <> ''),
            CONSTRAINT ck_notifications_read_after_created
                CHECK (read_at IS NULL OR read_at >= created_at)
        );
        CREATE INDEX ix_notifications_inbox
          ON notifications (org_id, recipient_user_id, created_at DESC, id DESC);
        CREATE INDEX ix_notifications_unread
          ON notifications (org_id, recipient_user_id, created_at DESC, id DESC)
          WHERE read_at IS NULL;
        CREATE UNIQUE INDEX uq_notifications_dedupe
          ON notifications (org_id, recipient_user_id, source_module, dedupe_key)
          WHERE dedupe_key IS NOT NULL;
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
    # No DELETE grant: an alert is never removed. UPDATE is limited to the read mark, so
    # the title, body and link of a sent alert cannot be changed by the application.
    op.execute(grant_app("notifications", ["SELECT", "INSERT"]))
    op.execute(f"GRANT UPDATE (read_at) ON notifications TO {APP_ROLE};")


def downgrade() -> None:
    op.execute("DROP TABLE notifications;")
