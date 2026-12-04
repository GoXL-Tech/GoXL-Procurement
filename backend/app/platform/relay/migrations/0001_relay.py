"""relay: one row per (event, consumer), so an event is delivered once to each consumer

The row is written in the **same transaction as the handler**, so a handler's effect and
the record that it ran commit together: a consumer can never half-run. The primary key
(outbox_id, consumer) is what makes delivery idempotent — a second relay claiming the same
pair blocks on the key and then sees the conflict.

Statuses: `pending` (claimed, being tried, or failed and still retryable), `done`,
`skipped` (the consumer's capability is not available to this organisation), `failed`
(gave up after max attempts; recorded in the audit log and no longer retried).

Revision ID: rel_0001
Revises:
Create Date: 2026-11-30
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "rel_0001"
down_revision = None
branch_labels = ("relay",)
depends_on = ("org_0001", "core_0002")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE relay_deliveries (
          outbox_id bigint NOT NULL,
          consumer varchar(64) NOT NULL,
          org_id uuid NOT NULL REFERENCES organisations (id),
          status varchar(16) NOT NULL DEFAULT 'pending'
            CONSTRAINT ck_relay_deliveries_status
            CHECK (status IN ('pending', 'done', 'skipped', 'failed')),
          attempts integer NOT NULL DEFAULT 0,
          last_error text,
          first_tried_at timestamptz NOT NULL DEFAULT now(),
          completed_at timestamptz,
          PRIMARY KEY (outbox_id, consumer)
        );
        CREATE INDEX ix_relay_deliveries_unfinished
          ON relay_deliveries (outbox_id) WHERE status = 'pending';
        """
    )
    op.execute(
        enable_rls(
            "relay_deliveries",
            {
                "relay_deliveries_tenant_select": ("SELECT", TENANT),
                "relay_deliveries_tenant_insert": ("INSERT", TENANT),
                "relay_deliveries_tenant_update": ("UPDATE", TENANT),
            },
        )
    )
    op.execute(grant_app("relay_deliveries", ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    op.execute("DROP TABLE relay_deliveries")
