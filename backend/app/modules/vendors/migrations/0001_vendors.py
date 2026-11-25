"""vendors: global profile (Layer A), verification history, buyer relationships (Layer B)

ADR-0004. Who can see what, enforced by forced row-level security:

| Table | Vendor (own org) | Buyer | Platform |
|---|---|---|---|
| vendor_profiles | read, create once, edit | read, only vendors it has a relationship with | read, verify |
| vendor_verification_history | read own | - | read, write |
| buyer_vendor_relationships | read own rows; answers only via vendors_respond() | own rows | - |
| vendor_relationship_history | read own rows | own rows | - |

The platform never sees buyer relationships (BR-104). A buyer finds vendors it has no
relationship with only through vendors_directory(), which returns a minimal card (D12).
Verification fields and GSTIN can be changed only by the platform (trigger), whatever
the calling code does.

Revision ID: ven_0001
Revises:
Create Date: 2026-11-24
"""

from alembic import op

from app.core.sql import enable_rls, grant_app

revision = "ven_0001"
down_revision = None
branch_labels = ("vendors",)
depends_on = ("org_0003", "core_0001")

KIND = "coalesce(current_setting('app.org_kind', true), '')"
OWN = "org_id = app_current_org()"
LAYER_A = "('pending_verification', 'approved', 'suspended', 'blacklisted')"
LAYER_B = (
    "('invited', 'pending_approval', 'approved', 'info_requested',"
    " 'rejected', 'suspended', 'inactive')"
)
FUNCTIONS = (
    "vendors_respond(uuid, text, text, uuid)",
    "vendors_directory(text, text, uuid, integer)",
)


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE vendor_profiles (
          org_id uuid PRIMARY KEY REFERENCES organisations (id),
          display_name varchar(200) NOT NULL,
          gstin varchar(15) NOT NULL,
          pan varchar(10),
          contact_name varchar(200),
          contact_email varchar(320),
          contact_phone varchar(20),
          address varchar(500),
          city varchar(100),
          state varchar(100),
          vendor_kind varchar(24) NOT NULL
            CHECK (vendor_kind IN ('material_supplier', 'service_provider', 'both')),
          vendor_type varchar(24)
            CHECK (vendor_type IN ('manufacturer', 'trader', 'stockist', 'fabricator',
                                   'distributor')),
          product_categories text[] NOT NULL DEFAULT '{{}}',
          service_categories text[] NOT NULL DEFAULT '{{}}',
          payment_terms varchar(200),
          certificates text[] NOT NULL DEFAULT '{{}}',
          verification_status varchar(24) NOT NULL DEFAULT 'pending_verification'
            CHECK (verification_status IN {LAYER_A}),
          verification_reason varchar(500),
          verified_at timestamptz,
          verified_by uuid,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          -- BR-101: at least one category
          CONSTRAINT ck_vendor_profiles_category
            CHECK (cardinality(product_categories) + cardinality(service_categories) >= 1)
        );
        -- BR-105: one global vendor account per GSTIN
        CREATE UNIQUE INDEX uq_vendor_profiles_gstin ON vendor_profiles (gstin);

        -- Only the platform sets verification fields or changes identity; a new profile
        -- always starts pending verification.
        CREATE FUNCTION vendors_profile_guard() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF app_is_platform() THEN
            IF TG_OP = 'UPDATE' AND (NEW.gstin, NEW.pan, NEW.display_name)
                IS DISTINCT FROM (OLD.gstin, OLD.pan, OLD.display_name) THEN
              RAISE EXCEPTION 'the platform verifies vendors but does not edit their identity';
            END IF;
            RETURN NEW;
          END IF;
          IF TG_OP = 'INSERT' THEN
            IF NEW.verification_status <> 'pending_verification' OR NEW.verified_at IS NOT NULL
               OR NEW.verified_by IS NOT NULL THEN
              RAISE EXCEPTION 'a new vendor profile starts pending verification';
            END IF;
          ELSIF (NEW.verification_status, NEW.verification_reason, NEW.verified_at,
                 NEW.verified_by, NEW.gstin, NEW.pan, NEW.display_name)
                IS DISTINCT FROM
                (OLD.verification_status, OLD.verification_reason, OLD.verified_at,
                 OLD.verified_by, OLD.gstin, OLD.pan, OLD.display_name) THEN
            RAISE EXCEPTION 'verification status and legal identity are set by the platform';
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER vendor_profiles_guard BEFORE INSERT OR UPDATE ON vendor_profiles
          FOR EACH ROW EXECUTE FUNCTION vendors_profile_guard();

        CREATE TABLE vendor_verification_history (
          id bigserial PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          from_status varchar(24),
          to_status varchar(24) NOT NULL CHECK (to_status IN {LAYER_A}),
          reason varchar(500),
          actor_user_id uuid,
          created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_vendor_verification_history_org
          ON vendor_verification_history (org_id, id);
        CREATE TRIGGER vendor_verification_history_append_only
          BEFORE UPDATE OR DELETE ON vendor_verification_history
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();

        CREATE TABLE buyer_vendor_relationships (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          vendor_org_id uuid NOT NULL REFERENCES vendor_profiles (org_id),
          buyer_name varchar(200) NOT NULL,
          status varchar(24) NOT NULL CHECK (status IN {LAYER_B}),
          initiated_by varchar(8) NOT NULL CHECK (initiated_by IN ('buyer', 'vendor')),
          vendor_code varchar(40),
          categories text[] NOT NULL DEFAULT '{{}}',
          payment_terms varchar(200),
          status_reason varchar(500),
          approved_by uuid,
          approved_at timestamptz,
          created_by uuid,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_buyer_vendor_relationships_pair UNIQUE (org_id, vendor_org_id),
          CHECK (org_id <> vendor_org_id)
        );
        CREATE UNIQUE INDEX uq_buyer_vendor_relationships_code
          ON buyer_vendor_relationships (org_id, vendor_code) WHERE vendor_code IS NOT NULL;
        CREATE INDEX ix_buyer_vendor_relationships_vendor
          ON buyer_vendor_relationships (vendor_org_id);

        CREATE TABLE vendor_relationship_history (
          id bigserial PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          relationship_id uuid NOT NULL REFERENCES buyer_vendor_relationships (id),
          vendor_org_id uuid NOT NULL,
          from_status varchar(24),
          to_status varchar(24) NOT NULL CHECK (to_status IN {LAYER_B}),
          reason varchar(500),
          actor_user_id uuid,
          actor_org_id uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_vendor_relationship_history_rel
          ON vendor_relationship_history (relationship_id, id);
        CREATE TRIGGER vendor_relationship_history_append_only
          BEFORE UPDATE OR DELETE ON vendor_relationship_history
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();

        -- The vendor's only way to change a relationship: accept or decline an invitation,
        -- or answer a request for information. Runs in the vendor's own tenant context.
        CREATE FUNCTION vendors_respond(p_rel uuid, p_action text, p_note text, p_actor uuid)
        RETURNS TABLE (buyer_org_id uuid, from_status text, to_status text)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE r buyer_vendor_relationships%ROWTYPE; v_to text;
        BEGIN
          IF {KIND} <> 'vendor' OR app_current_org() IS NULL THEN
            RAISE EXCEPTION 'only a vendor can answer a buyer relationship';
          END IF;
          SELECT * INTO r FROM buyer_vendor_relationships
            WHERE id = p_rel AND vendor_org_id = app_current_org() FOR UPDATE;
          IF NOT FOUND THEN
            RAISE EXCEPTION 'relationship not found' USING ERRCODE = 'no_data_found';
          END IF;
          v_to := CASE
            WHEN p_action = 'accept' AND r.status = 'invited' THEN 'pending_approval'
            WHEN p_action = 'decline' AND r.status = 'invited' THEN 'inactive'
            WHEN p_action = 'respond' AND r.status = 'info_requested' THEN 'pending_approval'
          END;
          IF v_to IS NULL THEN
            RAISE EXCEPTION 'cannot % a relationship that is %', p_action, r.status
              USING ERRCODE = 'check_violation';
          END IF;
          UPDATE buyer_vendor_relationships
            SET status = v_to, status_reason = p_note, updated_at = now() WHERE id = r.id;
          INSERT INTO vendor_relationship_history
            (org_id, relationship_id, vendor_org_id, from_status, to_status, reason,
             actor_user_id, actor_org_id)
          VALUES (r.org_id, r.id, r.vendor_org_id, r.status, v_to, p_note, p_actor,
                  app_current_org());
          RETURN QUERY SELECT r.org_id, r.status::text, v_to;
        END $$;

        -- Directory for buyers (D12): a minimal card only. Exact GSTIN or id lookup also finds
        -- vendors still pending verification (so a buyer can invite its existing
        -- suppliers); name/category search lists only verified vendors. Suspended and
        -- blacklisted vendors never appear (BR-103).
        CREATE FUNCTION vendors_directory(p_search text, p_gstin text, p_vendor uuid,
                                          p_limit integer)
        RETURNS TABLE (vendor_org_id uuid, display_name text, gstin text, city text,
                       state text, vendor_kind text, vendor_type text,
                       product_categories text[], service_categories text[],
                       verification_status text)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF {KIND} <> 'buyer' OR app_current_org() IS NULL THEN
            RAISE EXCEPTION 'the vendor directory is available to buyers only';
          END IF;
          RETURN QUERY
            SELECT p.org_id, p.display_name::text, p.gstin::text, p.city::text,
                   p.state::text, p.vendor_kind::text, p.vendor_type::text,
                   p.product_categories, p.service_categories, p.verification_status::text
            FROM vendor_profiles p
            WHERE CASE
              WHEN p_gstin IS NOT NULL OR p_vendor IS NOT NULL THEN
                (p_gstin IS NULL OR p.gstin = p_gstin)
                AND (p_vendor IS NULL OR p.org_id = p_vendor)
                AND p.verification_status IN ('pending_verification', 'approved')
              ELSE
                p.verification_status = 'approved'
                AND (p_search IS NULL
                     OR p.display_name ILIKE '%' || p_search || '%'
                     OR p_search = ANY (p.product_categories)
                     OR p_search = ANY (p.service_categories))
            END
            ORDER BY p.display_name
            LIMIT least(greatest(coalesce(p_limit, 20), 1), 50);
        END $$;
        """
    )
    op.execute(
        enable_rls(
            "vendor_profiles",
            {
                "vendor_profiles_own_select": ("SELECT", OWN),
                "vendor_profiles_own_insert": ("INSERT", f"{OWN} AND {KIND} = 'vendor'"),
                "vendor_profiles_own_update": ("UPDATE", OWN),
                "vendor_profiles_platform_select": ("SELECT", "app_is_platform()"),
                "vendor_profiles_platform_update": ("UPDATE", "app_is_platform()"),
                "vendor_profiles_buyer_select": (
                    "SELECT",
                    f"{KIND} = 'buyer' AND EXISTS (SELECT 1 FROM buyer_vendor_relationships r"
                    " WHERE r.org_id = app_current_org()"
                    " AND r.vendor_org_id = vendor_profiles.org_id)",
                ),
            },
        )
    )
    op.execute(grant_app("vendor_profiles", ["SELECT", "INSERT", "UPDATE"]))

    op.execute(
        enable_rls(
            "vendor_verification_history",
            {
                "vendor_verification_history_select": ("SELECT", f"{OWN} OR app_is_platform()"),
                "vendor_verification_history_platform_insert": ("INSERT", "app_is_platform()"),
                # registration writes the first row, and only "pending_verification"
                "vendor_verification_history_own_insert": (
                    "INSERT",
                    f"{OWN} AND {KIND} = 'vendor' AND to_status = 'pending_verification'"
                    " AND from_status IS NULL",
                ),
            },
        )
    )
    op.execute(grant_app("vendor_verification_history", ["SELECT", "INSERT"]))
    op.execute("GRANT USAGE ON SEQUENCE vendor_verification_history_id_seq TO goxl_app;")

    op.execute(
        enable_rls(
            "buyer_vendor_relationships",
            {
                "buyer_vendor_relationships_buyer": ("ALL", f"{OWN} AND {KIND} = 'buyer'"),
                "buyer_vendor_relationships_vendor_select": (
                    "SELECT",
                    f"vendor_org_id = app_current_org() AND {KIND} = 'vendor'",
                ),
            },
        )
    )
    op.execute(grant_app("buyer_vendor_relationships", ["SELECT", "INSERT", "UPDATE"]))

    op.execute(
        enable_rls(
            "vendor_relationship_history",
            {
                "vendor_relationship_history_buyer_select": (
                    "SELECT",
                    f"{OWN} AND {KIND} = 'buyer'",
                ),
                "vendor_relationship_history_buyer_insert": (
                    "INSERT",
                    f"{OWN} AND {KIND} = 'buyer'",
                ),
                "vendor_relationship_history_vendor_select": (
                    "SELECT",
                    f"vendor_org_id = app_current_org() AND {KIND} = 'vendor'",
                ),
            },
        )
    )
    op.execute(grant_app("vendor_relationship_history", ["SELECT", "INSERT"]))
    op.execute("GRANT USAGE ON SEQUENCE vendor_relationship_history_id_seq TO goxl_app;")

    for sig in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {sig} FROM PUBLIC;")
        op.execute(f"GRANT EXECUTE ON FUNCTION {sig} TO goxl_app;")
    op.execute("REVOKE ALL ON FUNCTION vendors_profile_guard() FROM PUBLIC;")


def downgrade() -> None:
    for sig in FUNCTIONS:
        op.execute(f"DROP FUNCTION {sig}")
    op.execute(
        "DROP TABLE vendor_relationship_history, buyer_vendor_relationships,"
        " vendor_verification_history, vendor_profiles"
    )
    op.execute("DROP FUNCTION vendors_profile_guard()")
