"""access: last *active* Super Admin protection, guarded user status, recovery cases

Founder correction 22 Nov 2026:
- the first Super Admin is appointed once by the platform; further Super Admins are
  appointed by an existing Super Admin;
- the last active Super Admin cannot be removed, suspended or disabled, including under
  concurrent operations;
- a recovery procedure exists for organisations that lose access to all Super Admins.

Revision ID: acc_0002
Revises: acc_0001
Create Date: 2026-11-22
"""

from alembic import op

from app.core.sql import TENANT, enable_rls

revision = "acc_0002"
down_revision = "acc_0001"
branch_labels = None
depends_on = ("idn_0003",)


def upgrade() -> None:
    op.execute(
        """
        -- Count only Super Admins whose accounts are active, and serialise with every other
        -- Super Admin change in the organisation (same advisory lock as the service and
        -- access_set_user_status), so concurrent removals cannot both succeed.
        CREATE OR REPLACE FUNCTION access_active_super_admins(p_org uuid) RETURNS integer
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
          SELECT count(*)::integer FROM user_roles
          WHERE org_id = p_org AND role_code = 'super_admin' AND identity_user_active(user_id)
        $$;
        REVOKE ALL ON FUNCTION access_active_super_admins(uuid) FROM PUBLIC;

        CREATE OR REPLACE FUNCTION access_keep_super_admin() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF OLD.role_code = 'super_admin'
             AND (SELECT status FROM organisation_public_info(OLD.org_id)) = 'active' THEN
            PERFORM pg_advisory_xact_lock(hashtext('access:' || OLD.org_id::text));
            IF access_active_super_admins(OLD.org_id) = 0 THEN
              RAISE EXCEPTION 'an active organisation must keep at least one active Super Admin';
            END IF;
          END IF;
          RETURN NULL;
        END $$;

        -- The only way the application can enable or disable an account. Runs in the
        -- caller's tenant context and refuses to disable the last active Super Admin.
        CREATE FUNCTION access_set_user_status(p_user uuid, p_status text) RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE v_org uuid := app_current_org();
        BEGIN
          IF v_org IS NULL OR app_is_platform() THEN
            RAISE EXCEPTION 'user status can only be changed inside the user''s organisation';
          END IF;
          PERFORM pg_advisory_xact_lock(hashtext('access:' || v_org::text));
          IF identity_set_user_status_internal(p_user, p_status) IS DISTINCT FROM v_org THEN
            RAISE EXCEPTION 'user not found';
          END IF;
          IF p_status = 'disabled'
             AND (SELECT status FROM organisation_public_info(v_org)) = 'active'
             AND access_active_super_admins(v_org) = 0 THEN
            RAISE EXCEPTION 'an active organisation must keep at least one active Super Admin';
          END IF;
        END $$;
        REVOKE ALL ON FUNCTION access_set_user_status(uuid, text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION access_set_user_status(uuid, text) TO goxl_app;

        -- Platform-only: contacts of the organisation's current Super Admins, used to warn
        -- them when a recovery case is approved.
        CREATE FUNCTION access_super_admin_contacts(p_org uuid)
        RETURNS TABLE (user_id uuid, email text, phone text)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF NOT app_is_platform() THEN
            RAISE EXCEPTION 'restricted to the platform context';
          END IF;
          RETURN QUERY
            SELECT b.user_id, b.email, b.phone FROM identity_org_users_brief(p_org) b
            JOIN user_roles r ON r.user_id = b.user_id AND r.org_id = p_org
            WHERE r.role_code = 'super_admin';
        END $$;
        REVOKE ALL ON FUNCTION access_super_admin_contacts(uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION access_super_admin_contacts(uuid) TO goxl_app;

        CREATE TABLE super_admin_recovery_cases (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          nominee_user_id uuid NOT NULL REFERENCES users (id),
          status varchar(16) NOT NULL DEFAULT 'open'
            CHECK (status IN ('open', 'approved', 'completed', 'cancelled')),
          verification jsonb NOT NULL,
          opened_by uuid NOT NULL,
          opened_at timestamptz NOT NULL DEFAULT now(),
          approved_by uuid,
          approved_at timestamptz,
          earliest_completion_at timestamptz,
          code_hash bytea,
          code_expires_at timestamptz,
          code_request_times timestamptz[] NOT NULL DEFAULT '{}',
          attempts integer NOT NULL DEFAULT 0,
          cancelled_by uuid,
          cancelled_at timestamptz,
          cancel_reason varchar(500),
          completed_at timestamptz,
          CONSTRAINT ck_recovery_four_eyes CHECK (approved_by IS NULL OR approved_by <> opened_by)
        );
        CREATE UNIQUE INDEX uq_recovery_one_live_case ON super_admin_recovery_cases (org_id)
          WHERE status IN ('open', 'approved');

        -- After approval and the 24 h cancellation window, the signed-in nominee asks for a
        -- code (sent to their verified contact). Each new code replaces the previous one;
        -- requests are rate-limited per case. Only the HMAC of the code is stored.
        CREATE FUNCTION access_recovery_issue_code(
          p_case uuid, p_user uuid, p_code_hash bytea, p_ttl_minutes integer,
          p_max_per_hour integer, p_max_attempts integer
        ) RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE c super_admin_recovery_cases%ROWTYPE;
        BEGIN
          SELECT * INTO c FROM super_admin_recovery_cases WHERE id = p_case FOR UPDATE;
          IF NOT FOUND OR c.org_id IS DISTINCT FROM app_current_org()
             OR c.nominee_user_id <> p_user OR NOT identity_user_active(p_user) THEN
            RETURN 'not_found';
          END IF;
          IF c.status IN ('completed', 'cancelled') THEN RETURN 'closed'; END IF;
          IF c.status <> 'approved' OR now() < c.earliest_completion_at THEN
            RETURN 'not_ready';
          END IF;
          IF c.attempts >= p_max_attempts THEN RETURN 'locked'; END IF;
          IF (SELECT count(*) FROM unnest(c.code_request_times) t
              WHERE t > now() - interval '1 hour') >= p_max_per_hour THEN
            RETURN 'rate_limited';
          END IF;
          UPDATE super_admin_recovery_cases
          SET code_hash = p_code_hash,
              code_expires_at = now() + make_interval(mins => p_ttl_minutes),
              code_request_times = array_append(
                ARRAY(SELECT t FROM unnest(code_request_times) t
                      WHERE t > now() - interval '1 hour'), now())
          WHERE id = p_case;
          RETURN 'ok';
        END $$;
        REVOKE ALL ON FUNCTION access_recovery_issue_code(uuid, uuid, bytea, integer, integer,
          integer) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION access_recovery_issue_code(uuid, uuid, bytea, integer, integer,
          integer) TO goxl_app;

        -- Nominee completes recovery with the current code. Attempts persist even on failure
        -- (no raise) and are capped per case across all codes. A used code is cleared.
        CREATE FUNCTION access_recovery_accept(
          p_case uuid, p_user uuid, p_code_hash bytea, p_max_attempts integer
        ) RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE c super_admin_recovery_cases%ROWTYPE;
        BEGIN
          SELECT * INTO c FROM super_admin_recovery_cases WHERE id = p_case FOR UPDATE;
          IF NOT FOUND OR c.org_id IS DISTINCT FROM app_current_org()
             OR c.nominee_user_id <> p_user THEN
            RETURN 'not_found';
          END IF;
          IF c.status IN ('completed', 'cancelled') THEN RETURN 'closed'; END IF;
          IF c.status <> 'approved' OR now() < c.earliest_completion_at THEN
            RETURN 'not_ready';
          END IF;
          IF c.attempts >= p_max_attempts THEN RETURN 'locked'; END IF;
          IF c.code_hash IS NULL THEN RETURN 'no_code'; END IF;
          IF c.code_expires_at < now() THEN RETURN 'expired'; END IF;
          IF c.code_hash <> p_code_hash THEN
            UPDATE super_admin_recovery_cases SET attempts = attempts + 1 WHERE id = p_case;
            IF c.attempts + 1 >= p_max_attempts THEN RETURN 'locked'; END IF;
            RETURN 'invalid';
          END IF;
          IF NOT identity_user_active(p_user) THEN RETURN 'not_found'; END IF;
          INSERT INTO user_roles (org_id, user_id, role_code, granted_by)
          VALUES (c.org_id, p_user, 'super_admin', c.approved_by)
          ON CONFLICT DO NOTHING;
          UPDATE super_admin_recovery_cases SET status = 'completed', completed_at = now(),
            code_hash = NULL, code_expires_at = NULL
          WHERE id = p_case;
          RETURN 'ok';
        END $$;
        REVOKE ALL ON FUNCTION access_recovery_accept(uuid, uuid, bytea, integer) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION access_recovery_accept(uuid, uuid, bytea, integer) TO goxl_app;
        """
    )
    # The platform manages cases; the organisation can see its own and cancel them.
    op.execute(
        enable_rls(
            "super_admin_recovery_cases",
            {
                "recovery_platform": ("ALL", "app_is_platform()"),
                "recovery_tenant_read": ("SELECT", TENANT),
                "recovery_tenant_update": ("UPDATE", TENANT),
            },
        )
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON super_admin_recovery_cases TO goxl_app;")


def downgrade() -> None:
    op.execute(
        """
        DROP FUNCTION access_recovery_accept(uuid, uuid, bytea, integer);
        DROP FUNCTION access_recovery_issue_code(uuid, uuid, bytea, integer, integer, integer);
        DROP TABLE super_admin_recovery_cases;
        DROP FUNCTION access_super_admin_contacts(uuid);
        DROP FUNCTION access_set_user_status(uuid, text);
        """
    )
