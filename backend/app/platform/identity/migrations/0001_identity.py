"""identity: users, credentials, sessions, reset tokens, OTP challenges

Pre-authentication operations go through SECURITY DEFINER functions so the application
role never needs cross-tenant read access to identity tables.

Revision ID: idn_0001
Revises:
Create Date: 2026-11-22
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "idn_0001"
down_revision = None
branch_labels = ("identity",)
depends_on = ("org_0002", "audit_0001")

FUNCTIONS = {
    "identity_otp_create(uuid, text, text, text, bytea, integer, integer)": """
CREATE FUNCTION identity_otp_create(
  p_id uuid, p_channel text, p_destination text, p_purpose text, p_code_hash bytea,
  p_ttl_minutes integer, p_max_per_hour integer
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  PERFORM pg_advisory_xact_lock(hashtext('otp:' || p_destination));
  IF (SELECT count(*) FROM otp_challenges
      WHERE destination = p_destination AND created_at > now() - interval '1 hour')
     >= p_max_per_hour THEN
    RETURN false;
  END IF;
  INSERT INTO otp_challenges (id, channel, destination, purpose, code_hash, expires_at)
  VALUES (p_id, p_channel, p_destination, p_purpose, p_code_hash,
          now() + make_interval(mins => p_ttl_minutes));
  RETURN true;
END $$;""",
    "identity_otp_verify(uuid, bytea, bytea, integer, integer)": """
CREATE FUNCTION identity_otp_verify(
  p_id uuid, p_code_hash bytea, p_ticket_hash bytea, p_ticket_ttl_minutes integer,
  p_max_attempts integer
) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE c otp_challenges%ROWTYPE;
BEGIN
  SELECT * INTO c FROM otp_challenges WHERE id = p_id FOR UPDATE;
  IF NOT FOUND OR c.verified_at IS NOT NULL THEN RETURN 'invalid'; END IF;
  IF c.attempts >= p_max_attempts THEN RETURN 'locked'; END IF;
  IF c.expires_at < now() THEN RETURN 'expired'; END IF;
  IF c.code_hash = p_code_hash THEN
    UPDATE otp_challenges SET verified_at = now(), ticket_hash = p_ticket_hash,
      ticket_expires_at = now() + make_interval(mins => p_ticket_ttl_minutes)
    WHERE id = p_id;
    RETURN 'ok';
  END IF;
  UPDATE otp_challenges SET attempts = attempts + 1 WHERE id = p_id;
  IF c.attempts + 1 >= p_max_attempts THEN RETURN 'locked'; END IF;
  RETURN 'invalid';
END $$;""",
    "identity_ticket_consume(bytea)": """
CREATE FUNCTION identity_ticket_consume(p_ticket_hash bytea)
RETURNS TABLE (channel text, destination text)
LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
  UPDATE otp_challenges SET ticket_used_at = now()
  WHERE ticket_hash = p_ticket_hash AND ticket_used_at IS NULL AND ticket_expires_at > now()
  RETURNING channel::text, destination::text
$$;""",
    "identity_login_lookup(text)": """
CREATE FUNCTION identity_login_lookup(p_identifier text)
RETURNS TABLE (user_id uuid, org_id uuid, org_kind text, password_hash text,
               locked_until timestamptz, user_status text, contact text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT u.id, u.org_id, o.kind::text, c.password_hash, c.locked_until, u.status::text,
         coalesce(u.email, u.phone)::text
  FROM users u
  CROSS JOIN LATERAL organisation_public_info(u.org_id) o
  JOIN user_credentials c ON c.user_id = u.id
  WHERE (u.email IS NOT NULL AND lower(u.email) = lower(p_identifier))
     OR (u.phone IS NOT NULL AND u.phone = p_identifier)
$$;""",
    "identity_session_resolve(bytea)": """
CREATE FUNCTION identity_session_resolve(p_token_hash bytea)
RETURNS TABLE (session_id uuid, user_id uuid, org_id uuid, org_kind text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT s.id, u.id, u.org_id, o.kind::text
  FROM sessions s
  JOIN users u ON u.id = s.user_id
  CROSS JOIN LATERAL organisation_public_info(u.org_id) o
  WHERE s.token_hash = p_token_hash AND s.revoked_at IS NULL AND s.expires_at > now()
    AND u.status = 'active'
$$;""",
    "identity_reset_consume(bytea)": """
CREATE FUNCTION identity_reset_consume(p_token_hash bytea)
RETURNS TABLE (user_id uuid, org_id uuid)
LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
  UPDATE password_reset_tokens SET used_at = now()
  WHERE token_hash = p_token_hash AND used_at IS NULL AND expires_at > now()
  RETURNING user_id, org_id
$$;""",
}


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE users (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          full_name varchar(200) NOT NULL,
          email varchar(320),
          phone varchar(20),
          status varchar(16) NOT NULL DEFAULT 'active'
            CONSTRAINT ck_users_status CHECK (status IN ('active', 'disabled')),
          email_verified_at timestamptz,
          phone_verified_at timestamptz,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_users_contact CHECK (email IS NOT NULL OR phone IS NOT NULL)
        );
        CREATE UNIQUE INDEX uq_users_email ON users (lower(email)) WHERE email IS NOT NULL;
        CREATE UNIQUE INDEX uq_users_phone ON users (phone) WHERE phone IS NOT NULL;
        CREATE INDEX ix_users_org ON users (org_id);

        CREATE TABLE user_credentials (
          user_id uuid PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
          org_id uuid NOT NULL REFERENCES organisations (id),
          password_hash text NOT NULL,
          password_changed_at timestamptz NOT NULL DEFAULT now(),
          failed_attempts integer NOT NULL DEFAULT 0,
          locked_until timestamptz
        );

        CREATE TABLE sessions (
          id uuid PRIMARY KEY,
          user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
          org_id uuid NOT NULL REFERENCES organisations (id),
          token_hash bytea NOT NULL UNIQUE,
          created_at timestamptz NOT NULL DEFAULT now(),
          expires_at timestamptz NOT NULL,
          revoked_at timestamptz,
          user_agent varchar(400)
        );
        CREATE INDEX ix_sessions_user ON sessions (user_id);

        CREATE TABLE password_reset_tokens (
          id uuid PRIMARY KEY,
          user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
          org_id uuid NOT NULL REFERENCES organisations (id),
          token_hash bytea NOT NULL UNIQUE,
          expires_at timestamptz NOT NULL,
          used_at timestamptz,
          created_at timestamptz NOT NULL DEFAULT now()
        );

        -- Pre-tenant: no org_id. RLS forced with no app policy and no grants; reachable
        -- only through the identity_otp_* and identity_ticket_consume functions.
        CREATE TABLE otp_challenges (
          id uuid PRIMARY KEY,
          channel varchar(8) NOT NULL CONSTRAINT ck_otp_channel CHECK (channel IN ('email', 'sms')),
          destination varchar(320) NOT NULL,
          purpose varchar(16) NOT NULL CONSTRAINT ck_otp_purpose CHECK (purpose IN ('signup')),
          code_hash bytea NOT NULL,
          expires_at timestamptz NOT NULL,
          attempts integer NOT NULL DEFAULT 0,
          verified_at timestamptz,
          ticket_hash bytea UNIQUE,
          ticket_expires_at timestamptz,
          ticket_used_at timestamptz,
          created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_otp_destination_time ON otp_challenges (destination, created_at);
        ALTER TABLE otp_challenges ENABLE ROW LEVEL SECURITY;
        ALTER TABLE otp_challenges FORCE ROW LEVEL SECURITY;
        """
    )
    for table in ("users", "user_credentials", "sessions", "password_reset_tokens"):
        op.execute(enable_rls(table, {f"{table}_tenant": ("ALL", TENANT)}))
        op.execute(grant_app(table, ["SELECT", "INSERT", "UPDATE"]))
    for signature, body in FUNCTIONS.items():
        op.execute(body)
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC;")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO goxl_app;")


def downgrade() -> None:
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION {signature}")
    op.execute(
        "DROP TABLE otp_challenges, password_reset_tokens, sessions, user_credentials, users"
    )
