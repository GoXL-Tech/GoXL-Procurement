"""access: role catalogue, documented defaults, assignments, overrides, scopes

Deny by default: role_default_permissions holds only defaults the founder documents
(docs/founder-requirements/permission-gap-register.md lists everything missing).

Revision ID: acc_0001
Revises:
Create Date: 2026-11-22
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "acc_0001"
down_revision = None
branch_labels = ("access",)
depends_on = ("idn_0002", "org_0003")  # audit is implied through identity

ROLES = [
    # code, name, org kind, source
    ("super_admin", "Super Admin", "buyer", "JM p.5"),
    ("project_manager", "Project Manager", "buyer", "JM p.5"),
    ("engineering_head", "Engineering Head", "buyer", "JM p.5"),
    ("engineering_officer", "Engineering Officer", "buyer", "JM p.5"),
    ("engineer_in_charge", "Engineer-in-charge", "buyer", "JM p.5"),
    ("department_head", "Department Head", "buyer", "JM p.5"),
    ("procurement_manager", "Procurement Manager", "buyer", "JM p.5"),
    ("procurement_officer", "Procurement Officer", "buyer", "JM p.5"),
    ("accounts_finance", "Accounts / Finance", "buyer", "JM p.5"),
    ("ceo", "CEO", "buyer", "JM p.5"),
    ("store_manager", "Store Manager", "buyer", "JM p.5"),
    ("store_in_charge", "Store In-charge", "buyer", "JM p.5"),
    ("vendor", "Vendor", "vendor", "JM p.5"),
    (
        "platform_administrator",
        "Platform Administrator",
        "platform",
        "founder brief v2.0 §7-8; founder review 22 Nov",
    ),
]

# Only documented defaults. Everything else: deny (see permission-gap-register.md).
DEFAULTS = [
    ("platform_administrator", "organisations.manage", "founder review 22 Nov: activation"),
    ("platform_administrator", "entitlements.manage", "founder review 22 Nov: module licensing"),
    (
        "platform_administrator",
        "access.assign_initial_admin",
        "founder review 22 Nov: initial Super Admin bootstrap",
    ),
    ("super_admin", "organisations.configure", "founder review 22 Nov: company configuration"),
    ("super_admin", "access.manage", "JM p.5: Super Admin manages access"),
]


def _values(rows: list[tuple[str, ...]]) -> str:
    return ",\n".join(
        "(" + ", ".join("'" + v.replace("'", "''") + "'" for v in r) + ")" for r in rows
    )


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE system_roles (
          code varchar(40) PRIMARY KEY,
          name varchar(100) NOT NULL,
          org_kind varchar(16) NOT NULL CHECK (org_kind IN ('buyer', 'vendor', 'platform')),
          source varchar(200) NOT NULL
        );
        INSERT INTO system_roles (code, name, org_kind, source) VALUES {_values(ROLES)};

        CREATE TABLE role_default_permissions (
          role_code varchar(40) NOT NULL REFERENCES system_roles (code),
          permission_id varchar(128) NOT NULL,
          source varchar(200) NOT NULL,
          PRIMARY KEY (role_code, permission_id)
        );
        INSERT INTO role_default_permissions (role_code, permission_id, source)
        VALUES {_values(DEFAULTS)};

        CREATE TABLE user_roles (
          org_id uuid NOT NULL REFERENCES organisations (id),
          user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
          role_code varchar(40) NOT NULL REFERENCES system_roles (code),
          granted_by uuid,
          granted_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (org_id, user_id, role_code)
        );
        CREATE INDEX ix_user_roles_user ON user_roles (user_id);

        -- Company-specific designation defaults: add (granted) or remove (not granted) a
        -- permission from a role's global default within one organisation.
        CREATE TABLE org_role_permissions (
          org_id uuid NOT NULL REFERENCES organisations (id),
          role_code varchar(40) NOT NULL REFERENCES system_roles (code),
          permission_id varchar(128) NOT NULL,
          granted boolean NOT NULL,
          updated_by uuid,
          updated_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (org_id, role_code, permission_id)
        );

        -- Inheritance exists only where an organisation configures it explicitly.
        CREATE TABLE org_role_inheritance (
          org_id uuid NOT NULL REFERENCES organisations (id),
          role_code varchar(40) NOT NULL REFERENCES system_roles (code),
          inherits_role_code varchar(40) NOT NULL REFERENCES system_roles (code),
          PRIMARY KEY (org_id, role_code, inherits_role_code),
          CHECK (role_code <> inherits_role_code)
        );

        CREATE TABLE user_permission_overrides (
          org_id uuid NOT NULL REFERENCES organisations (id),
          user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
          permission_id varchar(128) NOT NULL,
          effect varchar(8) NOT NULL CHECK (effect IN ('grant', 'deny')),
          updated_by uuid,
          updated_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (org_id, user_id, permission_id)
        );

        -- scope_id NULL = all of that type.
        CREATE TABLE user_scopes (
          org_id uuid NOT NULL REFERENCES organisations (id),
          user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
          scope_type varchar(16) NOT NULL
            CHECK (scope_type IN ('project', 'department', 'site', 'store')),
          scope_id uuid,
          CONSTRAINT uq_user_scopes UNIQUE NULLS NOT DISTINCT (org_id, user_id, scope_type, scope_id)
        );

        -- An active organisation must always keep at least one Super Admin.
        CREATE FUNCTION access_keep_super_admin() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF OLD.role_code = 'super_admin'
             AND (SELECT status FROM organisation_public_info(OLD.org_id)) = 'active'
             AND NOT EXISTS (SELECT 1 FROM user_roles
                             WHERE org_id = OLD.org_id AND role_code = 'super_admin') THEN
            RAISE EXCEPTION 'an active organisation must keep at least one Super Admin';
          END IF;
          RETURN NULL;
        END $$;
        CREATE CONSTRAINT TRIGGER user_roles_keep_super_admin
          AFTER DELETE OR UPDATE ON user_roles DEFERRABLE INITIALLY DEFERRED
          FOR EACH ROW EXECUTE FUNCTION access_keep_super_admin();

        -- Platform-only, once per organisation: appoint the initial Super Admin from the
        -- organisation's own active users with a verified contact.
        CREATE FUNCTION access_assign_initial_super_admin(p_org uuid, p_user uuid, p_actor uuid)
        RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE u record;
        BEGIN
          IF NOT app_is_platform() THEN
            RAISE EXCEPTION 'initial Super Admin can only be assigned by the platform';
          END IF;
          IF (SELECT kind FROM organisation_public_info(p_org)) IS DISTINCT FROM 'buyer' THEN
            RAISE EXCEPTION 'not a buyer organisation';
          END IF;
          PERFORM pg_advisory_xact_lock(hashtext('access:' || p_org::text));
          IF EXISTS (SELECT 1 FROM user_roles WHERE org_id = p_org AND role_code = 'super_admin') THEN
            RAISE EXCEPTION 'organisation already has a Super Admin';
          END IF;
          SELECT * INTO u FROM identity_org_users_brief(p_org) b WHERE b.user_id = p_user;
          IF NOT FOUND THEN
            RAISE EXCEPTION 'user does not belong to this organisation';
          END IF;
          IF u.status <> 'active' OR NOT u.contact_verified THEN
            RAISE EXCEPTION 'user must be active with a verified email or phone';
          END IF;
          INSERT INTO user_roles (org_id, user_id, role_code, granted_by)
          VALUES (p_org, p_user, 'super_admin', p_actor);
        END $$;
        """
    )
    for table in ("system_roles", "role_default_permissions"):
        op.execute(grant_app(table, ["SELECT"]))
    for table in (
        "user_roles",
        "org_role_permissions",
        "org_role_inheritance",
        "user_permission_overrides",
        "user_scopes",
    ):
        op.execute(enable_rls(table, {f"{table}_tenant": ("ALL", TENANT)}))
        op.execute(grant_app(table, ["SELECT", "INSERT", "UPDATE", "DELETE"]))
    for sig in ("access_assign_initial_super_admin(uuid, uuid, uuid)", "access_keep_super_admin()"):
        op.execute(f"REVOKE ALL ON FUNCTION {sig} FROM PUBLIC;")
    op.execute(
        "GRANT EXECUTE ON FUNCTION access_assign_initial_super_admin(uuid, uuid, uuid) TO goxl_app;"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION access_assign_initial_super_admin(uuid, uuid, uuid)")
    op.execute(
        "DROP TABLE user_scopes, user_permission_overrides, org_role_inheritance,"
        " org_role_permissions, user_roles, role_default_permissions, system_roles"
    )
    op.execute("DROP FUNCTION access_keep_super_admin()")
