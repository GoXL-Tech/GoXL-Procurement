"""vendors: GSTIN / PAN check results (BR-002, D22, ADR-0009)

Every check is kept (append-only) with its provenance: which provider answered, whether
the result is simulated, who asked for it and when. A simulated result is never
"verified".

Who sees what: the vendor sees its own checks; a company sees the checks of vendors it is
checking or working with (same rule as documents) and may run a new check for them; the
GoXL platform sees nothing (ADR-0016).

Revision ID: ven_0006
Revises: ven_0005
Create Date: 2026-11-25
"""

from alembic import op

from app.core.sql import enable_rls, grant_app

revision = "ven_0006"
down_revision = "ven_0005"
branch_labels = None
depends_on = None

KIND = "coalesce(current_setting('app.org_kind', true), '')"
ENGAGED = (
    "EXISTS (SELECT 1 FROM buyer_vendor_relationships r WHERE r.org_id = app_current_org()"
    " AND r.vendor_org_id = vendor_tax_checks.org_id AND r.status IN ('pending_check',"
    " 'pending_approval', 'info_requested', 'approved', 'suspended'))"
)


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE vendor_tax_checks (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES vendor_profiles (org_id),
          gstin varchar(15) NOT NULL,
          pan varchar(10),
          provider varchar(32) NOT NULL,
          simulated boolean NOT NULL,
          checksum_ok boolean NOT NULL,
          state_code varchar(2),
          state_name varchar(80),
          pan_matches_gstin boolean,
          pan_holder_type varchar(40),
          gstin_status varchar(16) NOT NULL CHECK (gstin_status IN
            ('active', 'cancelled', 'suspended', 'not_found', 'not_checked', 'unavailable')),
          registered_name varchar(200),
          trade_name varchar(200),
          taxpayer_type varchar(60),
          registration_date date,
          name_matches boolean,
          outcome varchar(16) NOT NULL CHECK (outcome IN ('verified', 'not_verified', 'problem')),
          problems text[] NOT NULL DEFAULT '{}',
          note varchar(300) NOT NULL DEFAULT '',
          requested_by_org uuid NOT NULL,
          requested_by_user uuid,
          checked_at timestamptz NOT NULL DEFAULT now(),
          CHECK (NOT (simulated AND outcome = 'verified'))
        );
        CREATE INDEX ix_vendor_tax_checks_org ON vendor_tax_checks (org_id, checked_at DESC);
        CREATE TRIGGER vendor_tax_checks_append_only BEFORE UPDATE OR DELETE
          ON vendor_tax_checks FOR EACH ROW EXECUTE FUNCTION app_forbid_change();
        """
    )
    op.execute(
        enable_rls(
            "vendor_tax_checks",
            {
                "vendor_tax_checks_own_select": (
                    "SELECT",
                    f"org_id = app_current_org() AND {KIND} = 'vendor'",
                ),
                "vendor_tax_checks_own_insert": (
                    "INSERT",
                    f"org_id = app_current_org() AND {KIND} = 'vendor'"
                    " AND requested_by_org = app_current_org()",
                ),
                "vendor_tax_checks_buyer_select": ("SELECT", f"{KIND} = 'buyer' AND {ENGAGED}"),
                "vendor_tax_checks_buyer_insert": (
                    "INSERT",
                    f"{KIND} = 'buyer' AND requested_by_org = app_current_org() AND {ENGAGED}",
                ),
            },
        )
    )
    op.execute(grant_app("vendor_tax_checks", ["SELECT", "INSERT"]))


def downgrade() -> None:
    op.execute("DROP TABLE vendor_tax_checks")
