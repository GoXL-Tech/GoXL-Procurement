"""core: narrow functions that let the event relay drain the outbox

`outbox_events` is written by every module inside its own transaction (app.core.events),
but delivery needs two things no tenant-scoped caller has:

- reading events **across organisations**, which the tenant RLS policy forbids;
- setting `published_at`, for which the application role has no UPDATE grant.

Both are SECURITY DEFINER functions here rather than a wider grant, so the application
role still cannot read or change the outbox of another organisation by ordinary SQL. They
are for the relay (`app.platform.relay`); nothing else should call them.

Revision ID: core_0002
Revises: core_0001
Create Date: 2026-11-30
"""

from alembic import op

revision = "core_0002"
down_revision = "core_0001"
branch_labels = None
depends_on = None

FUNCTIONS = ("outbox_pending(integer)", "outbox_mark_published(bigint)")


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION outbox_pending(p_limit integer)
        RETURNS TABLE (id bigint, org_id uuid, module text, event_type text,
                       event_version integer, payload jsonb, occurred_at timestamptz)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
          SELECT e.id, e.org_id, e.module::text, e.event_type::text, e.event_version,
                 e.payload, e.occurred_at
          FROM outbox_events e
          WHERE e.published_at IS NULL
          ORDER BY e.id
          LIMIT greatest(coalesce(p_limit, 0), 0)
        $$;

        CREATE FUNCTION outbox_mark_published(p_id bigint) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE hit integer;
        BEGIN
          UPDATE outbox_events SET published_at = now()
            WHERE id = p_id AND published_at IS NULL;
          GET DIAGNOSTICS hit = ROW_COUNT;
          RETURN hit = 1;
        END $$;
        """
    )
    for fn in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC;")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO goxl_app;")


def downgrade() -> None:
    for fn in FUNCTIONS:
        op.execute(f"DROP FUNCTION {fn}")
