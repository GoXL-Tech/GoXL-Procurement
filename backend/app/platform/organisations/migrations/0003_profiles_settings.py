"""organisations: company profile, settings, rule presets, business-model profiles,
and organisations_register()

Seeded values come only from the founder's documents
(docs/founder-requirements/approval-matrix.md §4, business-model-variations.md).
Unknown values are left empty, never guessed.

Revision ID: org_0003
Revises: org_0002
Create Date: 2026-11-22
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "org_0003"
down_revision = "org_0002"
branch_labels = None
depends_on = None

REGISTER = "organisations_register(uuid, text, text)"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE rule_presets (
          code varchar(32) PRIMARY KEY,
          name varchar(100) NOT NULL,
          min_quotations integer NOT NULL,
          stock_guard varchar(8) NOT NULL CHECK (stock_guard IN ('warn', 'block')),
          match_tolerance_bp integer NOT NULL,
          optional_modules_note varchar(200) NOT NULL,
          source varchar(200) NOT NULL
        );
        INSERT INTO rule_presets VALUES
          ('simple', 'Simple flow (recommended)', 2, 'warn', 200, 'all optional modules on',
           'screenshot 03-org-setup; JM p.10'),
          ('small_business', 'Small business', 2, 'warn', 500,
           '7 modules hidden - list not in sources (D20)', 'screenshot 03-org-setup; JM p.10'),
          ('mid_size', 'Mid-size company', 3, 'block', 200, 'all optional modules on',
           'screenshot 03-org-setup; JM p.10'),
          ('large_enterprise', 'Large enterprise', 3, 'block', 100,
           'not stated in sources (D20)', 'JM p.10 (card footer cut off in screenshot 03)');

        CREATE TABLE business_model_profiles (
          code varchar(32) PRIMARY KEY,
          name varchar(100) NOT NULL,
          description varchar(300) NOT NULL,
          hidden_modules text[] NOT NULL DEFAULT '{}',
          terminology jsonb NOT NULL DEFAULT '{}'::jsonb,
          notes varchar(300) NOT NULL DEFAULT ''
        );
        INSERT INTO business_model_profiles VALUES
          ('epc', 'EPC contractor',
           'Turnkey engineering, procurement and construction - plant, utilities, pipelines',
           '{}', '{"tender_project_plan": "Tender & Project Plan",
                   "project_capex_setup": "Project & CAPEX Setup"}',
           'All modules on (screenshots 01, 07a)'),
          ('civil', 'Civil & infrastructure contractor',
           'Roads, buildings, bridges, water and township works',
           '{}', '{}', 'No differences documented (D21)'),
          ('manufacturer', 'Manufacturing / plant capex',
           'Capex for new lines, expansions and plant utilities',
           '{}', '{"tender_project_plan": "Capex Approval and Plan"}',
           'Further renames not documented (D21)'),
          ('general_contractor', 'Other contractor / service company',
           'Any project-based company - MEP, fit-outs, installation, services',
           '{market_intelligence,negotiation}', '{}',
           'Market Rate Intelligence and Negotiation & Auction off (JM p.4)');

        CREATE TABLE organisation_profiles (
          org_id uuid PRIMARY KEY REFERENCES organisations (id),
          org_kind varchar(16) NOT NULL CHECK (org_kind IN ('buyer', 'vendor')),
          legal_name varchar(200) NOT NULL,
          gstin varchar(15),
          pan varchar(10),
          cin varchar(21),
          address varchar(500),
          city varchar(100),
          state varchar(100),
          employees integer CHECK (employees >= 0),
          purchase_team_size integer CHECK (purchase_team_size >= 0),
          sites integer CHECK (sites >= 0),
          contact_name varchar(200),
          contact_email varchar(320),
          contact_phone varchar(20),
          gstin_status varchar(16) NOT NULL DEFAULT 'not_verified',
          pan_status varchar(16) NOT NULL DEFAULT 'not_verified',
          updated_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE UNIQUE INDEX uq_organisation_profiles_gstin
          ON organisation_profiles (org_kind, gstin) WHERE gstin IS NOT NULL;

        CREATE TABLE organisation_settings (
          org_id uuid PRIMARY KEY REFERENCES organisations (id),
          business_model varchar(32) NOT NULL REFERENCES business_model_profiles (code),
          company_size varchar(8) CHECK (company_size IN ('small', 'medium', 'large')),
          company_size_suggested varchar(8)
            CHECK (company_size_suggested IN ('small', 'medium', 'large')),
          rule_preset varchar(32) REFERENCES rule_presets (code),
          min_quotations integer CHECK (min_quotations >= 1),
          stock_guard varchar(8) CHECK (stock_guard IN ('warn', 'block')),
          match_tolerance_bp integer CHECK (match_tolerance_bp BETWEEN 0 AND 10000),
          non_l1_reason_required boolean NOT NULL DEFAULT true,
          gst_hold_enabled boolean NOT NULL DEFAULT true,
          updated_by uuid,
          updated_at timestamptz NOT NULL DEFAULT now()
        );

        CREATE FUNCTION organisations_register(p_id uuid, p_kind text, p_name text)
        RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF p_kind NOT IN ('buyer', 'vendor') THEN
            RAISE EXCEPTION 'only buyer or vendor organisations can register';
          END IF;
          INSERT INTO organisations (id, kind, name, status)
          VALUES (p_id, p_kind, p_name, 'pending_activation');
        END $$;
        """
    )
    for table in ("rule_presets", "business_model_profiles"):
        op.execute(grant_app(table, ["SELECT"]))
    # The Platform Administrator may read a company's identity (to vet it before
    # activation) but not change it; settings stay tenant-only.
    op.execute(
        enable_rls(
            "organisation_profiles",
            {
                "organisation_profiles_tenant": ("ALL", TENANT),
                "organisation_profiles_platform_read": ("SELECT", "app_is_platform()"),
            },
        )
    )
    op.execute(
        enable_rls("organisation_settings", {"organisation_settings_tenant": ("ALL", TENANT)})
    )
    for table in ("organisation_profiles", "organisation_settings"):
        op.execute(grant_app(table, ["SELECT", "INSERT", "UPDATE"]))
    op.execute(f"REVOKE ALL ON FUNCTION {REGISTER} FROM PUBLIC;")
    op.execute(f"GRANT EXECUTE ON FUNCTION {REGISTER} TO goxl_app;")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {REGISTER}")
    op.execute(
        "DROP TABLE organisation_settings, organisation_profiles,"
        " business_model_profiles, rule_presets"
    )
