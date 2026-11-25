"""vendors: Vendor Management screen (JM p.13-14) — fixed product categories, per-company
blacklist, vendors added by a company and claimed by the vendor.

- Product categories: the 15 fixed categories of the reference "Register new vendor" form
  (JM p.14), stored as codes. Enforced for new and changed rows (NOT VALID keeps any older
  development rows readable).
- Relationship status 'blacklisted': set by the company's approver with a reason; final —
  that company cannot invite the vendor again.
- A company may add a vendor that has not signed up yet. The vendor account is created
  unclaimed (claimed_at NULL) and the vendor claims it through an emailed set-password
  link. registered_by_org / claim_user_id record who added it and which user claims it.

Revision ID: ven_0005
Revises: ven_0004
Create Date: 2026-11-25
"""

from alembic import op

revision = "ven_0005"
down_revision = "ven_0004"
branch_labels = None
depends_on = None

KIND = "coalesce(current_setting('app.org_kind', true), '')"
PRODUCT_CATEGORIES = (
    "structural_steel",
    "reinforcement_steel",
    "cement",
    "cables_conductors",
    "aluminium_copper",
    "piping_fittings",
    "valves",
    "pumps",
    "transformers_switchgear",
    "motors_drives",
    "bearings_power_transmission",
    "hydraulics_pneumatics",
    "automation_controls",
    "tools_consumables",
    "fuel_lubricants",
)
LAYER_B = (
    "('invited', 'pending_check', 'pending_approval', 'approved', 'info_requested',"
    " 'rejected', 'suspended', 'inactive', 'blacklisted')"
)


def upgrade() -> None:
    allowed = ", ".join(f"'{c}'" for c in PRODUCT_CATEGORIES)
    op.execute(
        f"""
        ALTER TABLE vendor_profiles
          ADD COLUMN claimed_at timestamptz,
          ADD COLUMN registered_by_org uuid,
          ADD COLUMN claim_user_id uuid,
          ADD CONSTRAINT ck_vendor_profiles_product_categories
            CHECK (product_categories <@ ARRAY[{allowed}]::text[]) NOT VALID;
        UPDATE vendor_profiles SET claimed_at = created_at;

        ALTER TABLE buyer_vendor_relationships
          DROP CONSTRAINT buyer_vendor_relationships_status_check,
          ADD CONSTRAINT buyer_vendor_relationships_status_check CHECK (status IN {LAYER_B});
        ALTER TABLE vendor_relationship_history
          DROP CONSTRAINT vendor_relationship_history_to_status_check,
          ADD CONSTRAINT vendor_relationship_history_to_status_check
            CHECK (to_status IN {LAYER_B});

        -- The vendor marks its own account claimed the first time it uses it.
        CREATE OR REPLACE FUNCTION vendors_profile_guard() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'UPDATE' AND (NEW.gstin, NEW.pan, NEW.display_name, NEW.registered_by_org,
                                   NEW.claim_user_id)
              IS DISTINCT FROM (OLD.gstin, OLD.pan, OLD.display_name, OLD.registered_by_org,
                                OLD.claim_user_id) THEN
            RAISE EXCEPTION 'legal name, GSTIN and PAN cannot be changed here';
          END IF;
          IF TG_OP = 'UPDATE' AND OLD.claimed_at IS NOT NULL
             AND NEW.claimed_at IS DISTINCT FROM OLD.claimed_at THEN
            RAISE EXCEPTION 'a claimed vendor account stays claimed';
          END IF;
          RETURN NEW;
        END $$;

        DROP FUNCTION vendors_directory(text, text, uuid, integer);
        -- Directory for companies (D12): a minimal card, now with whether the vendor has
        -- claimed its account (a vendor added by a company and not yet claimed cannot answer
        -- invitations until it does).
        CREATE FUNCTION vendors_directory(p_search text, p_gstin text, p_vendor uuid,
                                          p_limit integer)
        RETURNS TABLE (vendor_org_id uuid, display_name text, gstin text, city text,
                       state text, vendor_kind text, vendor_type text,
                       product_categories text[], service_categories text[], claimed boolean)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF {KIND} <> 'buyer' OR app_current_org() IS NULL THEN
            RAISE EXCEPTION 'the vendor directory is available to buyers only';
          END IF;
          RETURN QUERY
            SELECT p.org_id, p.display_name::text, p.gstin::text, p.city::text,
                   p.state::text, p.vendor_kind::text, p.vendor_type::text,
                   p.product_categories, p.service_categories, p.claimed_at IS NOT NULL
            FROM vendor_profiles p
            WHERE (p_gstin IS NULL OR p.gstin = p_gstin)
              AND (p_vendor IS NULL OR p.org_id = p_vendor)
              AND (p_search IS NULL
                   OR p.display_name ILIKE '%' || p_search || '%'
                   OR p.city ILIKE '%' || p_search || '%'
                   OR p_search = ANY (p.product_categories)
                   OR p_search = ANY (p.service_categories))
            ORDER BY p.display_name
            LIMIT least(greatest(coalesce(p_limit, 20), 1), 50);
        END $$;
        REVOKE ALL ON FUNCTION vendors_directory(text, text, uuid, integer) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION vendors_directory(text, text, uuid, integer) TO goxl_app;
        """
    )


def downgrade() -> None:
    raise NotImplementedError("restore from backup to go back before ven_0005")
