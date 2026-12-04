"""audit_events: indexes for the history log screen (filter by person, area, record)

Revision ID: audit_0002
Revises: audit_0001
Create Date: 2026-11-30
"""

from alembic import op

revision = "audit_0002"
down_revision = "audit_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE INDEX ix_audit_events_org_actor ON audit_events (org_id, actor_user_id, id DESC);
        CREATE INDEX ix_audit_events_org_action ON audit_events (org_id, action, id DESC);
        CREATE INDEX ix_audit_events_org_subject
          ON audit_events (org_id, subject_type, subject_id, id DESC);
        CREATE INDEX ix_audit_events_org_id ON audit_events (org_id, id DESC);
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP INDEX ix_audit_events_org_actor, ix_audit_events_org_action,"
        " ix_audit_events_org_subject, ix_audit_events_org_id"
    )
