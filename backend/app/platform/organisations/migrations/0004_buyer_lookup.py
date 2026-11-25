"""organisations: organisations_find_buyer(gstin) — lets a signed-in vendor find the buyer
company it wants to apply to (vendors module, "vendor applies to a company").

Returns only the id and name of an *active* buyer with exactly that GSTIN, and only when
called in a vendor's context. No browsing: the vendor must already know the company's GSTIN.

Revision ID: org_0004
Revises: org_0003
Create Date: 2026-11-25
"""

from alembic import op

revision = "org_0004"
down_revision = "org_0003"
branch_labels = None
depends_on = None

SIGNATURE = "organisations_find_buyer(text)"


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION organisations_find_buyer(p_gstin text)
        RETURNS TABLE (org_id uuid, name text)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF coalesce(current_setting('app.org_kind', true), '') <> 'vendor' THEN
            RAISE EXCEPTION 'only vendors look up buyer companies';
          END IF;
          RETURN QUERY
            SELECT o.id, o.name::text FROM organisations o
            JOIN organisation_profiles p ON p.org_id = o.id
            WHERE p.org_kind = 'buyer' AND p.gstin = upper(trim(p_gstin))
              AND o.kind = 'buyer' AND o.status = 'active';
        END $$;
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC;")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SIGNATURE} TO goxl_app;")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {SIGNATURE}")
