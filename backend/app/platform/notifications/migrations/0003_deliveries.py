"""notifications: the delivery log of reminders that were actually sent.

- notification_deliveries: one row per reminder, per recipient, per channel, per day. It is
  the record of what the system tried to do and what came of it:
  `sent` (really delivered — in Phase 3 only the in-app inbox can say that),
  `pending_provider` (the company wants this channel, but no e-mail / SMS / WhatsApp
  provider is connected, so nothing left the system) or
  `failed` (it was tried and did not work; `last_error` says why and it may be retried).
- The unique key (company, event, recipient, channel, day) is what stops the same reminder
  going out twice in one day, and lets a retry update the same row instead of adding one.
- Forced RLS on org_id: a company sees only its own delivery log.

Revision ID: not_0003
Revises: not_0002
Create Date: 2026-11-30
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "not_0003"
down_revision = "not_0002"
branch_labels = None
depends_on = None

EVENTS = (
    "bill_overdue",
    "bill_due",
    "rfq_deadline",
    "delivery",
    "approval",
    "po_ack",
    "bulk_expiry",
    "invoice_issue",
    "gst_risk",
    "low_stock",
)
EVENT_LIST = ", ".join(f"'{e}'" for e in EVENTS)
CHANNELS = "'inapp', 'email', 'sms', 'whatsapp'"
STATUSES = "'sent', 'pending_provider', 'failed'"
RECIPIENTS = "'user', 'role', 'vendor'"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE notification_deliveries (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES organisations (id),
            event_kind varchar(32) NOT NULL,
            event_key varchar(200) NOT NULL,
            recipient_kind varchar(16) NOT NULL,
            recipient_id varchar(64) NOT NULL,
            recipient_name varchar(200),
            channel varchar(16) NOT NULL,
            status varchar(24) NOT NULL,
            notification_id uuid REFERENCES notifications (id),
            attempts smallint NOT NULL DEFAULT 1,
            last_error varchar(300),
            title varchar(200) NOT NULL,
            priority varchar(8) NOT NULL,
            project varchar(64),
            reference varchar(64),
            sent_on date NOT NULL DEFAULT current_date,
            requested_by uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_notification_deliveries_kind CHECK (event_kind IN ({EVENT_LIST})),
            CONSTRAINT ck_notification_deliveries_channel CHECK (channel IN ({CHANNELS})),
            CONSTRAINT ck_notification_deliveries_status CHECK (status IN ({STATUSES})),
            CONSTRAINT ck_notification_deliveries_recipient
                CHECK (recipient_kind IN ({RECIPIENTS})),
            CONSTRAINT ck_notification_deliveries_attempts CHECK (attempts BETWEEN 1 AND 10),
            -- Only the in-app channel can point at an inbox row, and only when it was sent.
            CONSTRAINT ck_notification_deliveries_inapp CHECK (
                notification_id IS NULL OR (channel = 'inapp' AND status = 'sent')
            )
        );
        CREATE UNIQUE INDEX uq_notification_deliveries_once_a_day
          ON notification_deliveries
             (org_id, event_key, recipient_kind, recipient_id, channel, sent_on);
        CREATE INDEX ix_notification_deliveries_log
          ON notification_deliveries (org_id, created_at DESC, id DESC);
        """
    )
    op.execute(
        enable_rls("notification_deliveries", {"notification_deliveries_tenant": ("ALL", TENANT)})
    )
    op.execute(grant_app("notification_deliveries", ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    op.execute("DROP TABLE notification_deliveries;")
