"""vendors: fixed service categories, vendor applications to a company

- Service / work categories: the 12 fixed categories of the reference vendor form (JM
  p.14). A company's own categories for a vendor must be one of the 27 product or service
  categories. Enforced for new and changed rows (NOT VALID keeps older rows readable).
- Relationship status 'applied': the vendor asked to work with a company (it found the
  company by its GSTIN). The company accepts (-> pending_check, then the usual two steps)
  or declines; the vendor may withdraw while it is still 'applied'.
- vendors_apply(): the vendor's only way to start a relationship. Refused when the
  company has rejected or blacklisted the vendor, when a relationship is already open,
  and above 20 open applications per vendor.

Revision ID: ven_0007
Revises: ven_0006
Create Date: 2026-11-25
"""

from alembic import op

revision = "ven_0007"
down_revision = "ven_0006"
branch_labels = None
depends_on = ("org_0004",)

KIND = "coalesce(current_setting('app.org_kind', true), '')"
PRODUCT = (
    "structural_steel", "reinforcement_steel", "cement", "cables_conductors",
    "aluminium_copper", "piping_fittings", "valves", "pumps", "transformers_switchgear",
    "motors_drives", "bearings_power_transmission", "hydraulics_pneumatics",
    "automation_controls", "tools_consumables", "fuel_lubricants",
)  # fmt: skip
SERVICE = (
    "civil_structural_works", "erection_fabrication", "electrical_works",
    "piping_mechanical_works", "painting_insulation", "scaffolding_shuttering",
    "equipment_hire", "transport_logistics", "inspection_testing", "maintenance_amc",
    "manpower_supply", "consultancy",
)  # fmt: skip
LAYER_B = (
    "('invited', 'applied', 'pending_check', 'pending_approval', 'approved',"
    " 'info_requested', 'rejected', 'suspended', 'inactive', 'blacklisted')"
)
MAX_OPEN_APPLICATIONS = 20


def _array(values: tuple[str, ...]) -> str:
    return "ARRAY[" + ", ".join(f"'{v}'" for v in values) + "]::text[]"


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE vendor_profiles
          ADD CONSTRAINT ck_vendor_profiles_service_categories
            CHECK (service_categories <@ {_array(SERVICE)}) NOT VALID;
        ALTER TABLE buyer_vendor_relationships
          ADD CONSTRAINT ck_buyer_vendor_relationships_categories
            CHECK (categories <@ {_array(PRODUCT + SERVICE)}) NOT VALID,
          DROP CONSTRAINT buyer_vendor_relationships_status_check,
          ADD CONSTRAINT buyer_vendor_relationships_status_check CHECK (status IN {LAYER_B});
        ALTER TABLE vendor_relationship_history
          DROP CONSTRAINT vendor_relationship_history_to_status_check,
          ADD CONSTRAINT vendor_relationship_history_to_status_check
            CHECK (to_status IN {LAYER_B});

        -- The vendor's only way to change a relationship: accept or decline an invitation,
        -- answer a question, or withdraw its own application.
        CREATE OR REPLACE FUNCTION vendors_respond(p_rel uuid, p_action text, p_note text,
                                                   p_actor uuid)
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
            WHEN p_action = 'accept' AND r.status = 'invited' THEN 'pending_check'
            WHEN p_action = 'decline' AND r.status = 'invited' THEN 'inactive'
            WHEN p_action = 'respond' AND r.status = 'info_requested' THEN 'pending_check'
            WHEN p_action = 'withdraw' AND r.status = 'applied' THEN 'inactive'
          END;
          IF v_to IS NULL THEN
            RAISE EXCEPTION 'cannot % a relationship that is %', p_action, r.status
              USING ERRCODE = 'check_violation';
          END IF;
          UPDATE buyer_vendor_relationships
            SET status = v_to, status_reason = p_note, checked_by = NULL, checked_at = NULL,
                updated_at = now()
            WHERE id = r.id;
          INSERT INTO vendor_relationship_history
            (org_id, relationship_id, vendor_org_id, from_status, to_status, reason,
             actor_user_id, actor_org_id)
          VALUES (r.org_id, r.id, r.vendor_org_id, r.status, v_to, p_note, p_actor,
                  app_current_org());
          RETURN QUERY SELECT r.org_id, r.status::text, v_to;
        END $$;

        CREATE FUNCTION vendors_apply(p_buyer uuid, p_buyer_name text, p_note text,
                                      p_actor uuid)
        RETURNS TABLE (relationship_id uuid, from_status text)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE v_vendor uuid := app_current_org(); r buyer_vendor_relationships%ROWTYPE;
                v_id uuid;
        BEGIN
          IF {KIND} <> 'vendor' OR v_vendor IS NULL THEN
            RAISE EXCEPTION 'only a vendor can apply to a company';
          END IF;
          IF (SELECT kind FROM organisation_public_info(p_buyer)) IS DISTINCT FROM 'buyer'
             OR (SELECT status FROM organisation_public_info(p_buyer)) IS DISTINCT FROM 'active'
          THEN
            RAISE EXCEPTION 'company not found' USING ERRCODE = 'no_data_found';
          END IF;
          PERFORM pg_advisory_xact_lock(hashtext('vendors-apply:' || v_vendor::text));
          SELECT * INTO r FROM buyer_vendor_relationships
            WHERE org_id = p_buyer AND vendor_org_id = v_vendor FOR UPDATE;
          IF FOUND AND r.status IN ('rejected', 'blacklisted') THEN
            RAISE EXCEPTION 'this company has turned down your company; it may invite you later'
              USING ERRCODE = 'check_violation';
          END IF;
          IF FOUND AND r.status <> 'inactive' THEN
            RAISE EXCEPTION 'you are already connected with this company (%)', r.status
              USING ERRCODE = 'check_violation';
          END IF;
          IF (SELECT count(*) FROM buyer_vendor_relationships
              WHERE vendor_org_id = v_vendor AND status = 'applied') >= {MAX_OPEN_APPLICATIONS}
          THEN
            RAISE EXCEPTION 'you have {MAX_OPEN_APPLICATIONS} open applications; wait for answers'
              USING ERRCODE = 'check_violation';
          END IF;
          IF FOUND THEN
            v_id := r.id;
            UPDATE buyer_vendor_relationships
              SET status = 'applied', initiated_by = 'vendor', status_reason = p_note,
                  checked_by = NULL, checked_at = NULL, check_note = NULL,
                  approved_by = NULL, approved_at = NULL, updated_at = now()
              WHERE id = v_id;
          ELSE
            v_id := gen_random_uuid();
            INSERT INTO buyer_vendor_relationships
              (id, org_id, vendor_org_id, buyer_name, status, initiated_by, status_reason,
               created_by)
            VALUES (v_id, p_buyer, v_vendor, p_buyer_name, 'applied', 'vendor', p_note,
                    p_actor);
          END IF;
          INSERT INTO vendor_relationship_history
            (org_id, relationship_id, vendor_org_id, from_status, to_status, reason,
             actor_user_id, actor_org_id)
          VALUES (p_buyer, v_id, v_vendor, r.status, 'applied', p_note, p_actor, v_vendor);
          RETURN QUERY SELECT v_id, r.status::text;
        END $$;
        REVOKE ALL ON FUNCTION vendors_apply(uuid, text, text, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION vendors_apply(uuid, text, text, uuid) TO goxl_app;
        """
    )


def downgrade() -> None:
    raise NotImplementedError("restore from backup to go back before ven_0007")
