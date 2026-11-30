"""notifications: a company's reminder rules (Notification Center, Rules tab).

- notification_rules: one row per company — which channels may be used, the lead times in
  days, and whether automatic scanning is wanted. A company that has never saved has no
  row and gets the reference defaults from `rules.py`.
- notification_rule_events: one row per reminder event the company watches (the ten event
  types of the prototype's Rules tab), so a new event type needs no schema change.
- Forced RLS on org_id: a company reads and changes only its own rules.
- Phase 2 stores the settings only. Nothing scans procurement data and nothing is sent by
  e-mail, SMS or WhatsApp yet.

Revision ID: not_0002
Revises: not_0001
Create Date: 2026-11-30
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "not_0002"
down_revision = "not_0001"
branch_labels = None
depends_on = None

# The ten reminder events of the prototype's Rules tab (Notify.kinds).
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


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE notification_rules (
            org_id uuid PRIMARY KEY REFERENCES organisations (id),
            channel_inapp boolean NOT NULL DEFAULT true,
            channel_email boolean NOT NULL DEFAULT true,
            channel_sms boolean NOT NULL DEFAULT true,
            channel_whatsapp boolean NOT NULL DEFAULT false,
            bill_lead_days smallint NOT NULL DEFAULT 5,
            delivery_lead_days smallint NOT NULL DEFAULT 3,
            rfq_lead_days smallint NOT NULL DEFAULT 2,
            approval_lead_days smallint NOT NULL DEFAULT 2,
            auto_scan boolean NOT NULL DEFAULT true,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by uuid,
            CONSTRAINT ck_notification_rules_lead_days CHECK (
                bill_lead_days BETWEEN 0 AND 90 AND delivery_lead_days BETWEEN 0 AND 90
                AND rfq_lead_days BETWEEN 0 AND 90 AND approval_lead_days BETWEEN 0 AND 90
            ),
            CONSTRAINT ck_notification_rules_one_channel CHECK (
                channel_inapp OR channel_email OR channel_sms OR channel_whatsapp
            )
        );
        CREATE TABLE notification_rule_events (
            org_id uuid NOT NULL REFERENCES notification_rules (org_id) ON DELETE CASCADE,
            event_type varchar(32) NOT NULL,
            enabled boolean NOT NULL DEFAULT true,
            PRIMARY KEY (org_id, event_type),
            CONSTRAINT ck_notification_rule_events_type CHECK (event_type IN ({EVENT_LIST}))
        );
        """
    )
    for table in ("notification_rules", "notification_rule_events"):
        name = f"{table}_tenant"
        op.execute(enable_rls(table, {name: ("ALL", TENANT)}))
        op.execute(grant_app(table, ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    op.execute("DROP TABLE notification_rule_events; DROP TABLE notification_rules;")
