"""identity: account status changes only through a guarded path

The application role loses UPDATE on users.status (it keeps UPDATE on the other columns).
identity_set_user_status_internal() can change it, but only functions owned by the schema
owner may call it; the access module wraps it with the last-active-Super-Admin check
(access_set_user_status). identity_user_active() is the published read used by that check.

Revision ID: idn_0003
Revises: idn_0002
Create Date: 2026-11-22
"""

from alembic import op

revision = "idn_0003"
down_revision = "idn_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        REVOKE UPDATE ON users FROM goxl_app;
        GRANT UPDATE (full_name, email, phone, email_verified_at, phone_verified_at)
          ON users TO goxl_app;

        CREATE FUNCTION identity_set_user_status_internal(p_user uuid, p_status text)
        RETURNS uuid
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE v_org uuid;
        BEGIN
          IF p_status NOT IN ('active', 'disabled') THEN
            RAISE EXCEPTION 'invalid user status';
          END IF;
          UPDATE users SET status = p_status WHERE id = p_user RETURNING org_id INTO v_org;
          IF v_org IS NULL THEN RAISE EXCEPTION 'user not found'; END IF;
          IF p_status = 'disabled' THEN
            UPDATE sessions SET revoked_at = now() WHERE user_id = p_user AND revoked_at IS NULL;
          END IF;
          RETURN v_org;
        END $$;
        REVOKE ALL ON FUNCTION identity_set_user_status_internal(uuid, text) FROM PUBLIC;

        CREATE FUNCTION identity_user_active(p_user uuid) RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
          SELECT coalesce((SELECT status = 'active' FROM users WHERE id = p_user), false)
        $$;
        REVOKE ALL ON FUNCTION identity_user_active(uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION identity_user_active(uuid) TO goxl_app;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP FUNCTION identity_user_active(uuid);
        DROP FUNCTION identity_set_user_status_internal(uuid, text);
        GRANT UPDATE ON users TO goxl_app;
        """
    )
