"""jobs: the scheduler's record of when each timed job last ran

scheduled_runs: one row per scheduled job (its registered name). The scheduler reads it to
decide what is due and writes it after each run, with the outcome. It is the scheduler's own
bookkeeping, written only by the operational command (owner role): forced row-level security
with no policy and no grant means the application role cannot read or change it at all.

Revision ID: job_0001
Revises:
Create Date: 2026-12-26
"""

from alembic import op

revision = "job_0001"
down_revision = None
branch_labels = ("jobs",)
depends_on = ("core_0001",)


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE scheduled_runs (
          name varchar(100) PRIMARY KEY,
          last_started_at timestamptz,
          last_finished_at timestamptz,
          last_status varchar(10) CHECK (last_status IN ('ok', 'failed')),
          last_detail jsonb,
          runs integer NOT NULL DEFAULT 0,
          failures integer NOT NULL DEFAULT 0
        );
        ALTER TABLE scheduled_runs ENABLE ROW LEVEL SECURITY;
        ALTER TABLE scheduled_runs FORCE ROW LEVEL SECURITY;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE scheduled_runs")
