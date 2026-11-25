"""vendors: each buyer company checks and approves its own vendors (founder decision
25 Nov 2026, ADR-0016). GoXL / the Platform Administrator no longer verifies vendors.

Removes the global verification layer:
- vendor_profiles loses verification_status / reason / verified_at / verified_by;
  vendor_verification_history is dropped; the platform loses all access to vendor rows.
- vendor_documents and vendor_bank_accounts keep only the vendor's own lifecycle
  (documents: current / superseded / withdrawn; accounts: active / inactive).

Adds the per-company, two-step approval:
- relationship status 'pending_check' between the vendor accepting and final approval:
    invited -> pending_check -> (step 1: checked) -> pending_approval -> (step 2) approved
- vendor_document_reviews: each company's accept / reject of each document.
- vendor_bank_account_checks: each company's verify / reject of each bank account.

Revision ID: ven_0004
Revises: ven_0003
Create Date: 2026-11-25
"""

from alembic import op

from app.core.sql import enable_rls, grant_app

revision = "ven_0004"
down_revision = "ven_0003"
branch_labels = None
depends_on = None

KIND = "coalesce(current_setting('app.org_kind', true), '')"
OWN = "org_id = app_current_org()"
LAYER_B = (
    "('invited', 'pending_check', 'pending_approval', 'approved', 'info_requested',"
    " 'rejected', 'suspended', 'inactive')"
)
# Relationship states in which a company is reviewing or working with the vendor.
ENGAGED = "('pending_check', 'pending_approval', 'info_requested', 'approved', 'suspended')"
BUYER_FUNCS = (
    "vendors_bank_accounts_for_buyer(uuid)",
    "vendors_bank_accounts_to_check(uuid)",
    "vendors_directory(text, text, uuid, integer)",
)


def upgrade() -> None:
    # -- 1. global verification out ------------------------------------------------------
    op.execute(
        """
        DROP TABLE vendor_verification_history;
        DROP POLICY vendor_profiles_platform_select ON vendor_profiles;
        DROP POLICY vendor_profiles_platform_update ON vendor_profiles;
        ALTER TABLE vendor_profiles
          DROP COLUMN verification_status, DROP COLUMN verification_reason,
          DROP COLUMN verified_at, DROP COLUMN verified_by;

        CREATE OR REPLACE FUNCTION vendors_profile_guard() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'UPDATE' AND (NEW.gstin, NEW.pan, NEW.display_name)
              IS DISTINCT FROM (OLD.gstin, OLD.pan, OLD.display_name) THEN
            RAISE EXCEPTION 'legal name, GSTIN and PAN cannot be changed here';
          END IF;
          RETURN NEW;
        END $$;

        DROP FUNCTION vendors_directory(text, text, uuid, integer);
        """
    )
    op.execute(
        f"""
        -- Directory for buyers (D12): a minimal card only, for any registered vendor.
        CREATE FUNCTION vendors_directory(p_search text, p_gstin text, p_vendor uuid,
                                          p_limit integer)
        RETURNS TABLE (vendor_org_id uuid, display_name text, gstin text, city text,
                       state text, vendor_kind text, vendor_type text,
                       product_categories text[], service_categories text[])
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF {KIND} <> 'buyer' OR app_current_org() IS NULL THEN
            RAISE EXCEPTION 'the vendor directory is available to buyers only';
          END IF;
          RETURN QUERY
            SELECT p.org_id, p.display_name::text, p.gstin::text, p.city::text,
                   p.state::text, p.vendor_kind::text, p.vendor_type::text,
                   p.product_categories, p.service_categories
            FROM vendor_profiles p
            WHERE (p_gstin IS NULL OR p.gstin = p_gstin)
              AND (p_vendor IS NULL OR p.org_id = p_vendor)
              AND (p_search IS NULL
                   OR p.display_name ILIKE '%' || p_search || '%'
                   OR p_search = ANY (p.product_categories)
                   OR p_search = ANY (p.service_categories))
            ORDER BY p.display_name
            LIMIT least(greatest(coalesce(p_limit, 20), 1), 50);
        END $$;
        """
    )

    # -- 2. relationships: the check step ------------------------------------------------
    op.execute(
        f"""
        ALTER TABLE buyer_vendor_relationships
          DROP CONSTRAINT buyer_vendor_relationships_status_check,
          ADD CONSTRAINT buyer_vendor_relationships_status_check CHECK (status IN {LAYER_B}),
          ADD COLUMN checked_by uuid,
          ADD COLUMN checked_at timestamptz,
          ADD COLUMN check_note varchar(500);
        ALTER TABLE vendor_relationship_history
          DROP CONSTRAINT vendor_relationship_history_to_status_check,
          ADD CONSTRAINT vendor_relationship_history_to_status_check
            CHECK (to_status IN {LAYER_B});

        -- The vendor's only way to change a relationship. Accepting an invitation, or
        -- answering a question, sends the vendor to the company's check step.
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
        """
    )

    # -- 3. documents: vendor lifecycle + each company's review ---------------------------
    op.execute(
        """
        DROP TRIGGER vendor_documents_guard ON vendor_documents;
        DROP POLICY vendor_documents_platform_select ON vendor_documents;
        DROP POLICY vendor_documents_platform_update ON vendor_documents;
        DROP POLICY vendor_documents_buyer_select ON vendor_documents;
        ALTER TABLE vendor_documents DROP CONSTRAINT vendor_documents_status_check;
        UPDATE vendor_documents SET status = 'current'
          WHERE status IN ('pending_review', 'accepted', 'rejected');
        ALTER TABLE vendor_documents
          ALTER COLUMN status SET DEFAULT 'current',
          ADD CONSTRAINT vendor_documents_status_check
            CHECK (status IN ('current', 'superseded', 'withdrawn')),
          DROP COLUMN review_reason, DROP COLUMN reviewed_by, DROP COLUMN reviewed_at;

        CREATE OR REPLACE FUNCTION vendors_document_guard() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'INSERT' THEN
            IF NEW.status <> 'current' THEN
              RAISE EXCEPTION 'a new document starts current';
            END IF;
            RETURN NEW;
          END IF;
          IF (NEW.id, NEW.org_id, NEW.doc_type, NEW.document_id, NEW.bank_account_id,
              NEW.title, NEW.valid_until, NEW.filename, NEW.file_type, NEW.size_bytes,
              NEW.uploaded_by, NEW.created_at)
             IS DISTINCT FROM
             (OLD.id, OLD.org_id, OLD.doc_type, OLD.document_id, OLD.bank_account_id,
              OLD.title, OLD.valid_until, OLD.filename, OLD.file_type, OLD.size_bytes,
              OLD.uploaded_by, OLD.created_at) THEN
            RAISE EXCEPTION 'document details cannot be changed; upload a new document';
          END IF;
          IF NEW.status IS DISTINCT FROM OLD.status
             AND NOT (OLD.status = 'current' AND NEW.status IN ('superseded', 'withdrawn')) THEN
            RAISE EXCEPTION 'a superseded or withdrawn document cannot be restored';
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER vendor_documents_guard BEFORE INSERT OR UPDATE ON vendor_documents
          FOR EACH ROW EXECUTE FUNCTION vendors_document_guard();

        CREATE TABLE vendor_document_reviews (
          org_id uuid NOT NULL REFERENCES organisations (id),
          vendor_document_id uuid NOT NULL REFERENCES vendor_documents (id),
          vendor_org_id uuid NOT NULL,
          decision varchar(8) NOT NULL CHECK (decision IN ('accepted', 'rejected')),
          reason varchar(500),
          reviewed_by uuid NOT NULL,
          reviewed_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (org_id, vendor_document_id),
          CHECK (decision = 'accepted' OR reason IS NOT NULL)
        );
        CREATE INDEX ix_vendor_document_reviews_vendor ON vendor_document_reviews (vendor_org_id);
        """
    )
    op.execute(
        enable_rls(
            "vendor_documents",
            {
                # Companies reviewing or working with the vendor see its current documents;
                # the API shows cheques only to people allowed to check or see bank details.
                "vendor_documents_buyer_select": (
                    "SELECT",
                    f"{KIND} = 'buyer' AND status = 'current'"
                    " AND EXISTS (SELECT 1 FROM buyer_vendor_relationships r"
                    " WHERE r.org_id = app_current_org()"
                    f" AND r.vendor_org_id = vendor_documents.org_id AND r.status IN {ENGAGED})",
                ),
            },
        )  # ENABLE / FORCE are repeated harmlessly; the table already has RLS
    )
    op.execute(
        enable_rls(
            "vendor_document_reviews",
            {
                "vendor_document_reviews_buyer": ("ALL", f"{OWN} AND {KIND} = 'buyer'"),
                "vendor_document_reviews_vendor_select": (
                    "SELECT",
                    f"vendor_org_id = app_current_org() AND {KIND} = 'vendor'",
                ),
            },
        )
    )
    op.execute(grant_app("vendor_document_reviews", ["SELECT", "INSERT", "UPDATE"]))

    # -- 4. bank accounts: vendor lifecycle + each company's check -------------------------
    op.execute(
        f"""
        DROP TRIGGER vendor_bank_accounts_guard ON vendor_bank_accounts;
        DROP POLICY vendor_bank_accounts_platform_select ON vendor_bank_accounts;
        DROP POLICY vendor_bank_accounts_platform_update ON vendor_bank_accounts;
        DROP INDEX uq_vendor_bank_accounts_fingerprint;
        ALTER TABLE vendor_bank_accounts DROP CONSTRAINT vendor_bank_accounts_status_check;
        UPDATE vendor_bank_accounts SET status = 'active' WHERE status <> 'inactive';
        ALTER TABLE vendor_bank_accounts
          ALTER COLUMN status SET DEFAULT 'active',
          ADD CONSTRAINT vendor_bank_accounts_status_check
            CHECK (status IN ('active', 'inactive')),
          DROP COLUMN status_reason, DROP COLUMN verified_at, DROP COLUMN verified_by;
        CREATE UNIQUE INDEX uq_vendor_bank_accounts_fingerprint
          ON vendor_bank_accounts (org_id, account_fingerprint) WHERE status = 'active';

        CREATE OR REPLACE FUNCTION vendors_bank_guard() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'INSERT' THEN
            IF NEW.status <> 'active' THEN
              RAISE EXCEPTION 'a new bank account starts active';
            END IF;
            RETURN NEW;
          END IF;
          IF (NEW.org_id, NEW.account_holder, NEW.bank_name, NEW.branch, NEW.ifsc,
              NEW.account_type, NEW.account_number_enc, NEW.account_last4,
              NEW.account_fingerprint, NEW.created_by, NEW.created_at)
             IS DISTINCT FROM
             (OLD.org_id, OLD.account_holder, OLD.bank_name, OLD.branch, OLD.ifsc,
              OLD.account_type, OLD.account_number_enc, OLD.account_last4,
              OLD.account_fingerprint, OLD.created_by, OLD.created_at) THEN
            RAISE EXCEPTION 'bank account details cannot be changed; add a new account';
          END IF;
          IF NEW.status IS DISTINCT FROM OLD.status AND OLD.status = 'inactive' THEN
            RAISE EXCEPTION 'an inactive bank account cannot be reactivated; add it again';
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER vendor_bank_accounts_guard BEFORE INSERT OR UPDATE
          ON vendor_bank_accounts FOR EACH ROW EXECUTE FUNCTION vendors_bank_guard();

        CREATE TABLE vendor_bank_account_checks (
          org_id uuid NOT NULL REFERENCES organisations (id),
          bank_account_id uuid NOT NULL REFERENCES vendor_bank_accounts (id),
          vendor_org_id uuid NOT NULL,
          decision varchar(8) NOT NULL CHECK (decision IN ('verified', 'rejected')),
          reason varchar(500),
          checked_by uuid NOT NULL,
          checked_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (org_id, bank_account_id),
          CHECK (decision = 'verified' OR reason IS NOT NULL)
        );
        CREATE INDEX ix_vendor_bank_account_checks_vendor
          ON vendor_bank_account_checks (vendor_org_id);

        DROP FUNCTION vendors_bank_accounts_for_buyer(uuid);
        -- Finance view and payments: accounts THIS company has verified, of a vendor it has
        -- APPROVED. Returns the ciphertext; the application decrypts, checks the finance
        -- permission and audits.
        CREATE FUNCTION vendors_bank_accounts_for_buyer(p_vendor uuid)
        RETURNS TABLE (id uuid, account_holder text, bank_name text, branch text, ifsc text,
                       account_type text, account_last4 text, account_number_enc bytea,
                       is_primary boolean, verified_at timestamptz)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF {KIND} <> 'buyer' OR app_current_org() IS NULL THEN
            RAISE EXCEPTION 'bank details are available to buyers only';
          END IF;
          IF NOT EXISTS (SELECT 1 FROM buyer_vendor_relationships r
                         WHERE r.org_id = app_current_org() AND r.vendor_org_id = p_vendor
                           AND r.status = 'approved') THEN
            RETURN;
          END IF;
          RETURN QUERY
            SELECT b.id, b.account_holder::text, b.bank_name::text, b.branch::text,
                   b.ifsc::text, b.account_type::text, b.account_last4::text,
                   b.account_number_enc, b.is_primary, c.checked_at
            FROM vendor_bank_accounts b
            JOIN vendor_bank_account_checks c
              ON c.bank_account_id = b.id AND c.org_id = app_current_org()
                 AND c.decision = 'verified'
            WHERE b.org_id = p_vendor AND b.status = 'active'
            ORDER BY b.is_primary DESC, b.created_at;
        END $$;

        -- Step-1 checker's view: the vendor's active accounts, masked, with this company's
        -- decision and a fraud signal: how many OTHER vendors of this same company use the
        -- same account. Nothing about other companies is counted or shown.
        CREATE FUNCTION vendors_bank_accounts_to_check(p_vendor uuid)
        RETURNS TABLE (id uuid, account_holder text, bank_name text, branch text, ifsc text,
                       account_type text, account_last4 text, is_primary boolean,
                       created_at timestamptz, decision text, reason text,
                       checked_at timestamptz, used_by_other_vendors integer)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE v_org uuid := app_current_org();
        BEGIN
          IF {KIND} <> 'buyer' OR v_org IS NULL THEN
            RAISE EXCEPTION 'bank checks are available to buyers only';
          END IF;
          IF NOT EXISTS (SELECT 1 FROM buyer_vendor_relationships r
                         WHERE r.org_id = v_org AND r.vendor_org_id = p_vendor
                           AND r.status IN {ENGAGED}) THEN
            RETURN;
          END IF;
          RETURN QUERY
            SELECT b.id, b.account_holder::text, b.bank_name::text, b.branch::text,
                   b.ifsc::text, b.account_type::text, b.account_last4::text, b.is_primary,
                   b.created_at, c.decision::text, c.reason::text, c.checked_at,
                   (SELECT count(DISTINCT o.org_id)::integer FROM vendor_bank_accounts o
                     JOIN buyer_vendor_relationships r2
                       ON r2.vendor_org_id = o.org_id AND r2.org_id = v_org
                     WHERE o.account_fingerprint = b.account_fingerprint
                       AND o.org_id <> b.org_id AND o.status = 'active')
            FROM vendor_bank_accounts b
            LEFT JOIN vendor_bank_account_checks c
              ON c.bank_account_id = b.id AND c.org_id = v_org
            WHERE b.org_id = p_vendor AND b.status = 'active'
            ORDER BY b.is_primary DESC, b.created_at;
        END $$;
        """
    )
    op.execute(
        enable_rls(
            "vendor_bank_account_checks",
            {
                "vendor_bank_account_checks_buyer": ("ALL", f"{OWN} AND {KIND} = 'buyer'"),
                "vendor_bank_account_checks_vendor_select": (
                    "SELECT",
                    f"vendor_org_id = app_current_org() AND {KIND} = 'vendor'",
                ),
            },
        )
    )
    op.execute(grant_app("vendor_bank_account_checks", ["SELECT", "INSERT", "UPDATE"]))
    for sig in BUYER_FUNCS:
        op.execute(f"REVOKE ALL ON FUNCTION {sig} FROM PUBLIC;")
        op.execute(f"GRANT EXECUTE ON FUNCTION {sig} TO goxl_app;")


def downgrade() -> None:
    raise NotImplementedError(
        "ven_0004 removes the global verification layer; restore from backup to go back"
    )
