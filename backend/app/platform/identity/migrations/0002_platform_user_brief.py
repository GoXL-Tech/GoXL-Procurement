"""identity: identity_org_users_brief(org) for the platform's initial-admin choice

Returns only what the Platform Administrator needs to appoint an organisation's initial
Super Admin. Refuses to run outside the platform context.

Revision ID: idn_0002
Revises: idn_0001
Create Date: 2026-11-22
"""

from alembic import op

revision = "idn_0002"
down_revision = "idn_0001"
branch_labels = None
depends_on = None

SIGNATURE = "identity_org_users_brief(uuid)"


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION identity_org_users_brief(p_org uuid)
        RETURNS TABLE (user_id uuid, full_name text, email text, phone text,
                       contact_verified boolean, status text)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF NOT app_is_platform() THEN
            RAISE EXCEPTION 'identity_org_users_brief is restricted to the platform context';
          END IF;
          RETURN QUERY
            SELECT u.id, u.full_name::text, u.email::text, u.phone::text,
                   (u.email_verified_at IS NOT NULL OR u.phone_verified_at IS NOT NULL),
                   u.status::text
            FROM users u WHERE u.org_id = p_org ORDER BY u.created_at;
        END $$;
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC;")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SIGNATURE} TO goxl_app;")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {SIGNATURE}")
