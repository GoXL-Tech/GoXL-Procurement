"""notifications: stamp a delivery with the Indian business day, not the server's day.

`sent_on` decides two things: which reminders count as "sent today", and whether the same
reminder has already gone out today. Its default was `current_date`, which is the database
server's day, while the application writes the day it works out itself. The default now
says the same thing the application does — the day in Asia/Kolkata — so a row inserted
without an explicit day cannot disagree with the counters.

Existing rows are left exactly as they are: the column only gets a new default.

Revision ID: not_0005
Revises: not_0004
Create Date: 2026-11-30
"""

from alembic import op

from app.platform.notifications.clock import SQL_BUSINESS_DAY

revision = "not_0005"
down_revision = "not_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        f"ALTER TABLE notification_deliveries ALTER COLUMN sent_on SET DEFAULT {SQL_BUSINESS_DAY};"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE notification_deliveries ALTER COLUMN sent_on SET DEFAULT current_date;")
