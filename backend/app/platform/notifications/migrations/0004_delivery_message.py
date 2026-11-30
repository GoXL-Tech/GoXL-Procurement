"""notifications: keep the message text with each delivery, for the Sent Log.

The Sent Log tab shows the words that were sent, not only the title. Phase 3 stored the
title but not the body, so the log could not show what the person actually received. One
column, filled when the delivery row is written; rows written before this change keep an
empty message.

Revision ID: not_0004
Revises: not_0003
Create Date: 2026-11-30
"""

from alembic import op

revision = "not_0004"
down_revision = "not_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE notification_deliveries ADD COLUMN message varchar(2000) NOT NULL DEFAULT '';"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE notification_deliveries DROP COLUMN message;")
